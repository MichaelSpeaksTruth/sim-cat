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
        """Generates lean 2-tab .xlsx, verifies zero bloat/legends, all derived formulas (=...), & numerical parity."""
        import math

        expected_sheets = ["Executive_Audit", "Axial_Profile"]
        excel_errors = ("#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A", "#NUM!")
        forbidden_bloat_tokens = ("Color Key", "Legend", "Blue (#", "Black (#", "Audit Notes", "Audit Status", "Traceability")

        # Case A: Constant D_eff (USER_SUPPLIED) -> strictly 18 columns on Axial_Profile
        inputs_const = AxialReactorInputs(
            temperature_k=673.15,
            total_pressure_pa=100e5,
            feed_mass_flow_kg_s=1.5e-5,
            bed_height_m=0.040,
            tube_diameter_m=0.008,
            pellet=CatalystPelletSpec(particle_diameter_m=0.00035, diffusivity_mode="USER_SUPPLIED", effective_diffusivity_override_m2_s=2.4e-7),
            physics=SolverPhysicsFlags(enable_pore_diffusion=True, enable_pressure_drop=True),
        )
        # Case B: Varying D_eff (BOSANQUET_AUTO) -> includes Col S (D_eff) and matches solver to machine precision
        inputs_bos = AxialReactorInputs(
            temperature_k=673.15,
            total_pressure_pa=100e5,
            feed_mass_flow_kg_s=1.5e-5,
            bed_height_m=0.040,
            tube_diameter_m=0.008,
            pellet=CatalystPelletSpec(particle_diameter_m=0.00035, diffusivity_mode="BOSANQUET_AUTO"),
            physics=SolverPhysicsFlags(enable_pore_diffusion=True, enable_pressure_drop=True),
        )

        for case_label, inputs, expected_ax_cols in [
            ("USER_SUPPLIED", inputs_const, 18),
            ("BOSANQUET_AUTO", inputs_bos, 19),
        ]:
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
                "effectiveDiffusivity": inputs.pellet.effective_diffusivity_override_m2_s,
                "enablePoreDiffusion": inputs.physics.enable_pore_diffusion,
                "enablePressureDrop": inputs.physics.enable_pressure_drop,
            }

            with tempfile.TemporaryDirectory() as tmpdir:
                out_path = Path(tmpdir) / f"SimCat_NH3_Audit_{case_label}.xlsx"
                export_audit_workbook_file(out_path, payload=payload)
                self.assertTrue(out_path.exists())

                wb = openpyxl.load_workbook(out_path, data_only=False)
                self.assertEqual(wb.sheetnames, expected_sheets)

                ws_exec = wb["Executive_Audit"]
                ws_ax = wb["Axial_Profile"]

                # Landscape 1-page print fit & clean compact dimensions
                for ws in (ws_exec, ws_ax):
                    self.assertEqual(ws.page_setup.orientation, "landscape")
                    self.assertEqual(ws.page_setup.fitToWidth, 1)
                    self.assertEqual(ws.page_setup.fitToHeight, 1)
                    self.assertIsNotNone(ws.freeze_panes)

                self.assertLessEqual(ws_exec.max_column, 8)
                self.assertEqual(ws_ax.max_column, expected_ax_cols)
                self.assertEqual(ws_ax.max_row, 15)  # row 1 title, 3 header, 4 units, 5..15 (11 stations)

                # Zero Excel errors & zero legend/color-instruction/notes bloat
                for sname in wb.sheetnames:
                    ws = wb[sname]
                    for row in ws.iter_rows(values_only=True):
                        for val in row:
                            if val is not None:
                                s_val = str(val)
                                for err_tok in excel_errors:
                                    self.assertNotIn(err_tok, s_val, f"Excel error {err_tok} in {sname}: {s_val}")
                                for bloat in forbidden_bloat_tokens:
                                    self.assertNotIn(bloat, s_val, f"Forbidden bloat '{bloat}' in {sname}: {s_val}")

                # Verify Table 1 has 3 columns (Parameter | Value | Units) and hides ON toggles
                t1_hdrs = [ws_exec.cell(row=4, column=c).value for c in range(1, 5)]
                self.assertEqual(t1_hdrs[:3], ["Parameter", "Value", "Units"])
                self.assertIsNone(t1_hdrs[3])
                exec_col_a = [ws_exec.cell(row=r, column=1).value for r in range(1, ws_exec.max_row + 1)]
                self.assertNotIn("Pore Diffusion Toggle", exec_col_a)
                self.assertNotIn("Pressure Drop Toggle", exec_col_a)

                # Verify Table 2 has 5 columns and only participating species
                t2_hdr_row = next(r for r in range(1, ws_exec.max_row + 1) if ws_exec.cell(row=r, column=1).value == "Species")
                t2_hdrs = [ws_exec.cell(row=t2_hdr_row, column=c).value for c in range(1, 7)]
                self.assertEqual(t2_hdrs[:5], ["Species", "MW [g/mol]", "Stoich nu_i", "dHf_298 [kJ/mol]", "S_298 [J/(mol*K)]"])
                self.assertIsNone(t2_hdrs[5])
                self.assertNotIn("Methane (CH4)", exec_col_a)
                self.assertNotIn("Helium (He)", exec_col_a)
                self.assertNotIn("Argon (Ar)", exec_col_a)

                stoich_idx = exec_col_a.index("Stoichiometric Mass Check") + 1
                self.assertTrue(str(ws_exec.cell(row=stoich_idx, column=2).value).startswith("=SUMPRODUCT("))

                # Verify Row 32 constants contain only R, D_eff, alpha (no eps_NH3, no Order n)
                tc_hdr_idx = next(r for r in range(1, ws_exec.max_row + 1) if ws_exec.cell(row=r, column=1).value == "Station")
                row32_vals = [ws_exec.cell(row=tc_hdr_idx - 1, column=c).value for c in range(1, 9)]
                self.assertNotIn("eps_NH3 [atm]", row32_vals)
                self.assertNotIn("Order n", row32_vals)
                self.assertEqual(row32_vals[0], "R [J/(mol*K)]")
                self.assertEqual(row32_vals[2], "D_eff [m^2/s]")
                self.assertEqual(row32_vals[4], "alpha")

                # Verify Table 3 Kinetics Check uses live formulas for T, k_f, k_r, K_eq (Model), (kf/kr)^0.5, Diff [%]
                for offset in range(1, 4):
                    r_tc = tc_hdr_idx + offset
                    for col_i in (2, 3, 4, 6, 7, 8):
                        v = ws_exec.cell(row=r_tc, column=col_i).value
                        self.assertIsInstance(v, str)
                        self.assertTrue(v.startswith("="), f"Table 3 row {r_tc} col {col_i} must be formula")

                # Verify KPIs (Outlet X, Equil X, Equil Residual formula, dP, eta_min, Max Mass Err)
                kpi_hdr_idx = next(r for r in range(1, ws_exec.max_row + 1) if ws_exec.cell(row=r, column=1).value == "Metric")
                for offset in (1, 3, 4, 5, 6):
                    kpi_val = ws_exec.cell(row=kpi_hdr_idx + offset, column=2).value
                    self.assertIsInstance(kpi_val, str)
                    self.assertTrue(kpi_val.startswith("="), f"KPI row {kpi_hdr_idx + offset} must be formula")

                # Verify Equilibrium Conversion is exact stoichiometric N2+3H2<=>2NH3 (and check Qp^2 == Kp^2)
                x_eq_pct = float(ws_exec.cell(row=kpi_hdr_idx + 2, column=2).value)
                self.assertGreater(x_eq_pct, 30.0)
                self.assertLess(x_eq_pct, 45.0)  # Old wrong 1:1 formula gave ~61.9%

                # Verify Axial_Profile derived columns are all formulas (=...) and clean textbook expressions
                derived_cols = (4, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18)
                for idx_st in range(11):
                    r_ax = 5 + idx_st
                    for c_i in derived_cols:
                        cell = ws_ax.cell(row=r_ax, column=c_i)
                        self.assertIsInstance(cell.value, str, f"Axial_Profile row {r_ax} col {c_i} must be formula")
                        self.assertTrue(cell.value.startswith("="))
                        self.assertEqual(cell.font.color.rgb[-6:], "000000")
                    # Ensure clean textbook formulas (no MAX(...,1E-9) or IF(AND(...)) defensive clutter)
                    self.assertNotIn("IF(AND(", str(ws_ax.cell(row=r_ax, column=13).value))
                    self.assertNotIn("1E-9", str(ws_ax.cell(row=r_ax, column=13).value))
                    self.assertEqual(str(ws_ax.cell(row=r_ax, column=15).value), f"=(3/(N{r_ax}^2))*(N{r_ax}/TANH(N{r_ax})-1)")

                # Verify numerical parity between Excel formulas and Python solver outputs
                def exec_val(label):
                    for r in range(1, ws_exec.max_row + 1):
                        if ws_exec.cell(row=r, column=1).value == label:
                            return ws_exec.cell(row=r, column=2).value
                    raise KeyError(label)

                sp_mws = {}
                for r in range(t2_hdr_row + 1, stoich_idx):
                    sp_name = str(ws_exec.cell(row=r, column=1).value)
                    for code in ("N2", "H2", "NH3"):
                        if f"({code})" in sp_name:
                            sp_mws[code] = float(ws_exec.cell(row=r, column=2).value)
                mw_n2, mw_h2, mw_nh3 = sp_mws["N2"], sp_mws["H2"], sp_mws["NH3"]

                m_dot = float(exec_val("Mass Flow m_dot"))
                f_n2_0 = float(ws_ax.cell(row=5, column=5).value)
                rho_cat = float(exec_val("Catalyst Density rho_cat"))
                eps_b = float(exec_val("Bed Voidage eps_b"))
                dp = float(exec_val("Pellet Diameter dp"))

                af = float(ws_exec.cell(row=tc_hdr_idx - 2, column=2).value)
                eaf = float(ws_exec.cell(row=tc_hdr_idx - 2, column=4).value)
                r_gas = float(ws_exec.cell(row=tc_hdr_idx - 1, column=2).value)
                deff_const = float(ws_exec.cell(row=tc_hdr_idx - 1, column=4).value)

                # Verify Equilibrium Residual Kp^2 - Qp^2 == 0 at outlet
                y_n2_0 = float(exec_val("Feed Mole Fraction y_N2,0"))
                y_h2_0 = float(exec_val("Feed Mole Fraction y_H2,0"))
                y_nh3_0 = float(exec_val("Feed Mole Fraction y_NH3,0"))
                t_out = float(ws_ax.cell(row=15, column=2).value)
                p_out_atm = float(ws_ax.cell(row=15, column=3).value) / 1.01325
                kp_out = 10.0 ** (
                    -2.691122 * math.log10(t_out) - 5.519265e-5 * t_out + 1.848863e-7 * (t_out ** 2) + 2001.6 / t_out + 2.6899
                )
                xeq = x_eq_pct / 100.0
                qp2_out = (
                    ((y_nh3_0 + 2.0 * y_n2_0 * xeq) ** 2)
                    * ((1.0 - 2.0 * y_n2_0 * xeq) ** 2)
                    / (y_n2_0 * (1.0 - xeq) * ((y_h2_0 - 3.0 * y_n2_0 * xeq) ** 3) * (p_out_atm ** 2))
                )
                self.assertAlmostEqual(kp_out ** 2 - qp2_out, 0.0, places=10)

                for idx_st in range(11):
                    r_ax = 5 + idx_st
                    nd = solver_nodes[idx_st * 6]
                    T_val = float(ws_ax.cell(row=r_ax, column=2).value)
                    P_bar = float(ws_ax.cell(row=r_ax, column=3).value)
                    F_n2 = float(ws_ax.cell(row=r_ax, column=5).value)
                    F_h2 = float(ws_ax.cell(row=r_ax, column=6).value)
                    F_nh3 = float(ws_ax.cell(row=r_ax, column=7).value)
                    D_eff = float(ws_ax.cell(row=r_ax, column=19).value) if expected_ax_cols == 19 else deff_const

                    F_tot = F_n2 + F_h2 + F_nh3
                    p_n2_bar, p_h2_bar, p_nh3_bar = F_n2 / F_tot * P_bar, F_h2 / F_tot * P_bar, F_nh3 / F_tot * P_bar
                    kf_xl = af * math.exp(-eaf / (r_gas * T_val))
                    p_n2_atm, p_h2_atm, p_nh3_atm = p_n2_bar / 1.01325, p_h2_bar / 1.01325, p_nh3_bar / 1.01325
                    kp_xl = 10.0 ** (
                        -2.691122 * math.log10(T_val) - 5.519265e-5 * T_val + 1.848863e-7 * (T_val ** 2) + 2001.6 / T_val + 2.6899
                    )
                    q_xl = p_nh3_atm / ((p_n2_atm ** 0.5) * (p_h2_atm ** 1.5))
                    r_int_xl = (
                        2.0 * kf_xl * p_n2_atm * (p_h2_atm ** 1.5) / p_nh3_atm * (1.0 - (q_xl / kp_xl) ** 2)
                    ) * 1000.0 / (3600.0 * rho_cat * (1.0 - eps_b))

                    c_n2_bulk = (p_n2_bar * 1e5) / (r_gas * T_val)
                    phi_s_xl = (dp / 2.0) * math.sqrt((abs(r_int_xl) * rho_cat) / (D_eff * c_n2_bulk))
                    eta_xl = (3.0 / (phi_s_xl ** 2)) * (phi_s_xl / math.tanh(phi_s_xl) - 1.0)
                    conv_xl = (f_n2_0 - F_n2) / f_n2_0 * 100.0
                    mass_err_xl = abs((F_n2 * mw_n2 + F_h2 * mw_h2 + F_nh3 * mw_nh3) / 1000.0 - m_dot) / m_dot * 100.0

                    self.assertAlmostEqual(r_int_xl, nd["r_intrinsic_mol_kg_s"], places=10)
                    self.assertAlmostEqual(phi_s_xl, 3.0 * nd["thiele_modulus"], places=2)
                    self.assertAlmostEqual(eta_xl, nd["effectiveness_factor"], places=4)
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
