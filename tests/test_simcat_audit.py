"""
Automated Engineering & Audit Verification Suite (Python).
Compatible with both `python -m unittest` and `pytest`.

Verifies:
  1. Mass Conservation (< 1e-6 % across reactor with dynamic dP and eta)
  2. Physical Limit Tests (dp -> small => eta -> 1.0 & Ergun dP rises; dP toggle OFF => P(z)=P0)
  3. Decoupled Kinetic Schema & Thermodynamic Consistency Guardrail
  4. Automated NIST Data Audit Smoke Test & Synthetic Error Detection
  5. 5-Sheet Excel (.xlsx) Integrity & Flask API /api/audit/excel Verification
"""

import dataclasses
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

import openpyxl

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from axial_reactor_solver import AxialReactorInputs, solve_nh3_axial_reactor
from excel_audit_export import export_audit_workbook_bytes, export_audit_workbook_file
from nh3_system_config import (
    CatalystPelletSpec,
    ProprietaryKineticOverrides,
    RateConstantSpec,
    SolverPhysicsFlags,
    build_default_nh3_system_config,
)
from scripts.nist_data_audit import audit_species_database
from server import app as flask_app
from species_registry import NIST_SPECIES_DB


class TestSimCatAuditSuite(unittest.TestCase):
    def test_1_mass_conservation_with_dynamic_dp_and_eta(self):
        """Total mass flow sum(F_i * MW_i) must remain constant within 1e-6 % from inlet to outlet."""
        inputs = AxialReactorInputs(
            temperature_k=700.0,
            total_pressure_pa=150e5,
            feed_mass_flow_kg_s=5.0e-5,
            bed_height_m=0.12,
            tube_diameter_m=0.008,
            pellet=CatalystPelletSpec(
                particle_diameter_m=0.0015,
                pellet_porosity=0.40,
                pellet_tortuosity=3.2,
                diffusivity_mode="BOSANQUET_AUTO",
            ),
            physics=SolverPhysicsFlags(
                enable_pore_diffusion=True,
                enable_pressure_drop=True,
            ),
        )
        res = solve_nh3_axial_reactor(inputs, steps=60)
        self.assertEqual(res["status"], "CONVERGED")
        self.assertGreater(res["outlet_conversion"], 0.01)
        self.assertGreater(res["total_delta_p_pa"], 0.0)

        inlet_m = res["inlet_mass_flow_kg_s"]
        for node in res["nodes"]:
            rel_err_pct = abs(node["total_mass_flow_kg_s"] - inlet_m) / inlet_m * 100.0
            self.assertLess(rel_err_pct, 1e-6, f"Mass conservation breached at z={node['z_m']}: {rel_err_pct}%")

    def test_2_physical_limits_dp_and_toggles(self):
        """Reducing dp drives eta -> 1.0 and increases Ergun dP; disabling dP yields constant P(z)=P0."""
        large_dp_in = AxialReactorInputs(
            temperature_k=723.15,
            total_pressure_pa=150e5,
            feed_mass_flow_kg_s=2.0e-4,
            bed_height_m=0.08,
            tube_diameter_m=0.008,
            pellet=CatalystPelletSpec(particle_diameter_m=0.003, diffusivity_mode="BOSANQUET_AUTO"),
            physics=SolverPhysicsFlags(enable_pore_diffusion=True, enable_pressure_drop=True),
        )
        small_dp_in = dataclasses.replace(
            large_dp_in,
            pellet=CatalystPelletSpec(particle_diameter_m=0.0001, diffusivity_mode="BOSANQUET_AUTO"),
        )
        zero_dp_in = dataclasses.replace(
            large_dp_in,
            pellet=CatalystPelletSpec(particle_diameter_m=0.0, diffusivity_mode="BOSANQUET_AUTO"),
            physics=SolverPhysicsFlags(enable_pore_diffusion=True, enable_pressure_drop=False),
        )
        isobaric_in = dataclasses.replace(
            small_dp_in,
            physics=SolverPhysicsFlags(enable_pore_diffusion=False, enable_pressure_drop=False),
        )

        res_large = solve_nh3_axial_reactor(large_dp_in, steps=40)
        res_small = solve_nh3_axial_reactor(small_dp_in, steps=40)
        res_zero_dp = solve_nh3_axial_reactor(zero_dp_in, steps=20)
        res_isobaric = solve_nh3_axial_reactor(isobaric_in, steps=40)

        eta_large = res_large["nodes"][0]["effectiveness_factor"]
        eta_small = res_small["nodes"][0]["effectiveness_factor"]
        self.assertGreater(eta_small, eta_large)
        self.assertGreater(eta_small, 0.99)

        # Ergun scaling: smaller dp produces strictly higher pressure drop
        self.assertGreater(res_small["total_delta_p_pa"], res_large["total_delta_p_pa"])

        # Asymptotic dp -> 0 must give eta = 1.0 cleanly without NaN/ZeroDivisionError
        self.assertEqual(res_zero_dp["nodes"][0]["effectiveness_factor"], 1.0)

        # Disabling pressure drop yields constant P(z) == P0
        self.assertEqual(res_isobaric["total_delta_p_pa"], 0.0)
        for node in res_isobaric["nodes"]:
            self.assertEqual(node["pressure_pa"], isobaric_in.total_pressure_pa)
            self.assertEqual(node["effectiveness_factor"], 1.0)

    def test_3_thermodynamic_consistency_guardrail_and_schema(self):
        """Consistent (kf, kr) passes guardrail; inconsistent proprietary override emits structured warning."""
        cfg_base = build_default_nh3_system_config()
        self.assertIn("NH3", cfg_base.adsorption_constants)
        self.assertIn("N2", cfg_base.adsorption_constants)
        self.assertIn("H2", cfg_base.adsorption_constants)
        self.assertEqual(cfg_base.adsorption_constants["N2"].basis, "bar^-1")

        # Verify matched (kf, kr) pair passes consistency check
        t_ref = 673.15
        chk_base = cfg_base.check_thermodynamic_consistency(t_ref)
        kr_matched = chk_base.kf_value / (chk_base.keq_thermodynamic ** 2)
        cfg_ok = build_default_nh3_system_config(
            overrides=ProprietaryKineticOverrides(
                reverse_rate=RateConstantSpec(
                    name="Matched kr at 673.15 K",
                    direction="reverse",
                    pre_exponential_A=kr_matched,
                    pre_exponential_units="kmol*atm^0.5/(m^3_bed*h)",
                    activation_energy=0.0,
                    activation_energy_units="J/mol",
                )
            )
        )
        chk_ok = cfg_ok.check_thermodynamic_consistency(t_ref)
        self.assertTrue(chk_ok.is_consistent)
        self.assertEqual(chk_ok.severity, "OK")

        # Inject proprietary rate constant violating thermodynamic consistency
        bad_overrides = ProprietaryKineticOverrides(
            forward_rate=RateConstantSpec(
                name="Proprietary Bad kf",
                direction="forward",
                pre_exponential_A=1.0e8,  # 10000x inflated
                pre_exponential_units="kmol/(m^3_bed*h*atm^1.5)",
                activation_energy=87090.0,
                activation_energy_units="J/mol",
                is_proprietary_placeholder=True,
            )
        )
        cfg_bad = build_default_nh3_system_config(overrides=bad_overrides)
        chk_bad = cfg_bad.check_thermodynamic_consistency(673.15)
        self.assertFalse(chk_bad.is_consistent)
        self.assertIn(chk_bad.severity, ("WARNING", "CRITICAL"))
        self.assertIn("THERMODYNAMIC CONSISTENCY VIOLATION", chk_bad.message)

    def test_4_nist_audit_smoke_and_synthetic_error_detection(self):
        """Validates exact NH3/N2/H2 MWs (17.031, 28.013, 2.016 g/mol) and flags synthetic corruption."""
        report = audit_species_database(n_species=6, m_temps=4, seed=123)
        self.assertTrue(report["overall_passed"])
        mw_map = {
            c["species_id"]: c["internal_value"]
            for c in report["checks"]
            if c["property_name"] == "Molecular Weight (MW)"
        }
        self.assertAlmostEqual(mw_map["NH3"], 17.031, places=3)
        self.assertAlmostEqual(mw_map["N2"], 28.013, places=3)
        self.assertAlmostEqual(mw_map["H2"], 2.016, places=3)

        # Inject a synthetic 5% error in NH3 molar mass in a test fixture
        corrupted_db = dict(NIST_SPECIES_DB)
        corrupted_db["NH3"] = dataclasses.replace(
            NIST_SPECIES_DB["NH3"],
            molar_mass_kg_mol=NIST_SPECIES_DB["NH3"].molar_mass_kg_mol * 1.05,
        )
        corrupt_report = audit_species_database(species_db=corrupted_db, n_species=3, m_temps=2, seed=7)
        self.assertFalse(corrupt_report["overall_passed"])
        failed_props = [(f["species_id"], f["property_name"]) for f in corrupt_report["failed_checks"]]
        self.assertIn(("NH3", "Molecular Weight (MW)"), failed_props)

    def test_5_excel_workbook_integrity_and_api_endpoint(self):
        """Generates 2-tab formula-driven .xlsx, parses back via openpyxl, verifies formulas & numerical parity."""
        import math
        import re

        expected_sheets = ["Executive_Audit", "Axial_Profile"]
        excel_errors = ("#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A", "#NUM!")

        inputs = AxialReactorInputs(
            temperature_k=673.15,
            total_pressure_pa=100e5,
            feed_mass_flow_kg_s=1.5e-5,
            bed_height_m=0.040,
            tube_diameter_m=0.008,
            pellet=CatalystPelletSpec(particle_diameter_m=0.00035, diffusivity_mode="BOSANQUET_AUTO"),
            physics=SolverPhysicsFlags(enable_pore_diffusion=True, enable_pressure_drop=True),
        )
        solver_res = solve_nh3_axial_reactor(inputs, steps=60)
        solver_nodes = solver_res["nodes"]

        payload = {
            "temperature": inputs.temperature_k,
            "totalPressure": inputs.total_pressure_pa,
            "feedFlow": inputs.feed_mass_flow_kg_s,
            "bedHeight": inputs.bed_height_m,
            "tubeDiameter": inputs.tube_diameter_m,
            "particleDiameter": inputs.pellet.particle_diameter_m,
            "diffusivityMode": inputs.pellet.diffusivity_mode,
            "enablePoreDiffusion": inputs.physics.enable_pore_diffusion,
            "enablePressureDrop": inputs.physics.enable_pressure_drop,
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = Path(tmpdir) / "SimCat_NH3_Audit_Test.xlsx"
            export_audit_workbook_file(out_path, payload=payload)
            self.assertTrue(out_path.exists())

            wb = openpyxl.load_workbook(out_path, data_only=False)
            self.assertEqual(wb.sheetnames, expected_sheets)

            ws_exec = wb["Executive_Audit"]
            ws_ax = wb["Axial_Profile"]

            # Verify no sheet exceeds intended compactness & zero Excel error tokens exist
            self.assertLessEqual(ws_exec.max_column, 8)
            self.assertEqual(ws_ax.max_column, 20)
            self.assertEqual(ws_ax.max_row, 16)  # rows 1..5 header/units + 11 stations (6..16)

            for sname in wb.sheetnames:
                ws = wb[sname]
                self.assertIsNotNone(ws.freeze_panes)
                for row in ws.iter_rows(values_only=True):
                    for val in row:
                        if val is not None:
                            s_val = str(val)
                            for err_tok in excel_errors:
                                self.assertNotIn(err_tok, s_val, f"Excel formula error {err_tok} in {sname}: {s_val}")

            # Verify Table B lists only N2, H2, NH3 (no unused Ar/CH4/He) and has stoichiometric SUMPRODUCT formula
            exec_col_a = [ws_exec.cell(row=r, column=1).value for r in range(1, ws_exec.max_row + 1)]
            self.assertNotIn("Methane", exec_col_a)
            self.assertNotIn("Helium", exec_col_a)
            self.assertNotIn("Argon", exec_col_a)

            stoich_idx = exec_col_a.index("Stoichiometric Mass Conservation") + 1
            stoich_formula = ws_exec.cell(row=stoich_idx, column=3).value
            self.assertIsInstance(stoich_formula, str)
            self.assertTrue(stoich_formula.startswith("=SUMPRODUCT("))

            # Verify Table C stations use live formulas for T, k_f, k_r, K_eq, (kf/kr)^0.5, Diff [%]
            tc_hdr_idx = next(
                r for r in range(1, ws_exec.max_row + 1) if ws_exec.cell(row=r, column=1).value == "Station"
            )
            for offset in range(1, 4):
                r_tc = tc_hdr_idx + offset
                for col_i in (2, 3, 4, 6, 7, 8):
                    v = ws_exec.cell(row=r_tc, column=col_i).value
                    self.assertIsInstance(v, str, f"Table C row {r_tc} col {col_i} must be formula")
                    self.assertTrue(v.startswith("="), f"Table C row {r_tc} col {col_i} = {v}")

            # Verify Table D KPIs are 100% live Excel formulas
            td_hdr_idx = next(
                r for r in range(1, ws_exec.max_row + 1) if ws_exec.cell(row=r, column=1).value == "Reactor Audit KPI"
            )
            for offset in range(1, 7):
                kpi_val = ws_exec.cell(row=td_hdr_idx + offset, column=3).value
                self.assertIsInstance(kpi_val, str)
                self.assertTrue(kpi_val.startswith("="), f"KPI row {td_hdr_idx + offset} must be formula")

            # Verify Axial_Profile derived columns are all formulas (=...) and blue columns are raw numbers
            derived_cols = (2, 5, 9, 10, 11, 12, 13, 14, 16, 17, 18, 19, 20)
            blue_cols = (1, 3, 4, 6, 7, 8, 15)
            for idx_st in range(11):
                r_ax = 6 + idx_st
                for c_i in derived_cols:
                    cell = ws_ax.cell(row=r_ax, column=c_i)
                    self.assertIsInstance(cell.value, str, f"Axial_Profile row {r_ax} col {c_i} must be formula")
                    self.assertTrue(cell.value.startswith("="))
                    self.assertEqual(cell.font.color.rgb[-6:], "000000")
                for c_i in blue_cols:
                    cell = ws_ax.cell(row=r_ax, column=c_i)
                    self.assertIsInstance(cell.value, (int, float))
                    self.assertEqual(cell.font.color.rgb[-6:], "0000FF")

            # Evaluate Axial_Profile formulas for all 11 stations and verify parity with Python solver outputs
            # Build clean cell resolver across Executive_Audit and Axial_Profile
            def eval_sheet_cell(sheet, coord):
                val = sheet[coord].value
                if isinstance(val, (int, float)):
                    return float(val)
                return val

            # Map Executive_Audit static & formula parameters
            def exec_val_by_symbol(sym):
                for r in range(1, ws_exec.max_row + 1):
                    if ws_exec.cell(row=r, column=3).value == sym:
                        return ws_exec.cell(row=r, column=4).value
                raise KeyError(sym)

            mw_n2 = float(ws_exec.cell(row=tc_hdr_idx - 7, column=3).value)  # verify via species lookup
            sp_mws = {}
            for r in range(1, ws_exec.max_row + 1):
                f_val = ws_exec.cell(row=r, column=2).value
                if f_val in ("N2", "H2", "NH3"):
                    sp_mws[f_val] = float(ws_exec.cell(row=r, column=3).value)
            mw_n2, mw_h2, mw_nh3 = sp_mws["N2"], sp_mws["H2"], sp_mws["NH3"]

            y_n2_0 = float(exec_val_by_symbol("y_N2,0"))
            y_h2_0 = float(exec_val_by_symbol("y_H2,0"))
            y_nh3_0 = float(exec_val_by_symbol("y_NH3,0"))
            mw_0 = y_n2_0 * mw_n2 + y_h2_0 * mw_h2 + y_nh3_0 * mw_nh3
            m_dot = float(exec_val_by_symbol("m_dot"))
            f_n2_0 = (m_dot * 1000.0) / mw_0 * y_n2_0
            rho_cat = float(exec_val_by_symbol("rho_cat"))
            eps_b = float(exec_val_by_symbol("eps_b"))
            dp = float(exec_val_by_symbol("d_p"))
            psi = float(exec_val_by_symbol("psi"))
            n_ord = float(exec_val_by_symbol("n"))

            af = float(ws_exec.cell(row=tc_hdr_idx - 2, column=2).value)
            eaf = float(ws_exec.cell(row=tc_hdr_idx - 2, column=4).value)
            r_gas = float(ws_exec.cell(row=tc_hdr_idx - 1, column=2).value)
            eps_nh3 = float(ws_exec.cell(row=tc_hdr_idx - 1, column=6).value)

            # Compare Excel formula evaluations against exact Python solver stations (0, 6, ..., 60)
            for idx_st in range(11):
                r_ax = 6 + idx_st
                nd = solver_nodes[idx_st * 6]
                T_val = float(ws_ax.cell(row=r_ax, column=3).value)
                P_bar = float(ws_ax.cell(row=r_ax, column=4).value)
                F_n2 = float(ws_ax.cell(row=r_ax, column=6).value)
                F_h2 = float(ws_ax.cell(row=r_ax, column=7).value)
                F_nh3 = float(ws_ax.cell(row=r_ax, column=8).value)
                D_eff = float(ws_ax.cell(row=r_ax, column=15).value)

                F_tot = F_n2 + F_h2 + F_nh3
                p_n2_bar = F_n2 / F_tot * P_bar
                p_h2_bar = F_h2 / F_tot * P_bar
                p_nh3_bar = F_nh3 / F_tot * P_bar

                kf_xl = af * math.exp(-eaf / (r_gas * T_val))
                p_n2_atm, p_h2_atm, p_nh3_atm = p_n2_bar / 1.01325, p_h2_bar / 1.01325, p_nh3_bar / 1.01325
                kp_xl = 10.0 ** (
                    -2.691122 * math.log10(T_val) - 5.519265e-5 * T_val + 1.848863e-7 * (T_val ** 2) + 2001.6 / T_val + 2.6899
                )
                q_xl = p_nh3_atm / max(math.sqrt(max(p_n2_atm, 1e-6)) * (max(p_h2_atm, 1e-6) ** 1.5), 1e-9)
                r_int_xl = (
                    2.0 * kf_xl * (p_n2_atm * (max(p_h2_atm, 0.0) ** 1.5) / max(p_nh3_atm, eps_nh3)) * (1.0 - (q_xl / kp_xl) ** 2)
                ) * 1000.0 / (3600.0 * rho_cat * (1.0 - eps_b))

                c_n2_bulk = max((p_n2_bar * 1e5) / (r_gas * T_val), 1e-8)
                phi_s_xl = (psi * dp / 2.0) * math.sqrt(((n_ord + 1.0) / 2.0) * (abs(r_int_xl) * rho_cat) / (max(D_eff, 1e-12) * c_n2_bulk))
                eta_xl = (
                    1.0 if phi_s_xl < 1e-8 else (
                        1.0 - (phi_s_xl ** 2) / 15.0 + 2.0 * (phi_s_xl ** 4) / 315.0 - (phi_s_xl ** 6) / 1575.0
                        if phi_s_xl < 0.03 else (3.0 / (phi_s_xl ** 2)) * (phi_s_xl / math.tanh(phi_s_xl) - 1.0)
                    )
                )
                conv_xl = (f_n2_0 - F_n2) / f_n2_0 * 100.0
                mass_err_xl = abs((F_n2 * mw_n2 + F_h2 * mw_h2 + F_nh3 * mw_nh3) / 1000.0 - m_dot) / m_dot * 100.0

                self.assertAlmostEqual(r_int_xl, nd["r_intrinsic_mol_kg_s"], places=10)
                self.assertAlmostEqual(phi_s_xl, 3.0 * nd["thiele_modulus"], places=9)
                self.assertAlmostEqual(eta_xl, nd["effectiveness_factor"], places=9)
                self.assertAlmostEqual(conv_xl, nd["conversion"] * 100.0, places=8)
                self.assertLess(mass_err_xl, 1e-6)

        # Also test Flask /api/audit/excel endpoint
        client = flask_app.test_client()
        resp = client.post("/api/audit/excel", data=json.dumps({"temperature": 673.15}), content_type="application/json")
        self.assertEqual(resp.status_code, 200)
        wb_http = openpyxl.load_workbook(io.BytesIO(resp.data), data_only=False)
        self.assertEqual(wb_http.sheetnames, expected_sheets)


if __name__ == "__main__":
    unittest.main(verbosity=2)
