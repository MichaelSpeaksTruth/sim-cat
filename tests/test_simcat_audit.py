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
        """Generates 5-sheet .xlsx, parses back via openpyxl, verifies zero formula errors & required columns."""
        expected_sheets = [
            "01_Audit_Summary_&_Metadata",
            "02_Species_&_NIST_Audit",
            "03_Inputs_&_Catalyst_Specs",
            "04_Kinetics_&_Equilibrium_Trace",
            "05_Axial_Solver_Profile",
        ]
        excel_errors = ("#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A", "#NUM!")

        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = Path(tmpdir) / "SimCat_NH3_Audit_Test.xlsx"
            export_audit_workbook_file(out_path)
            self.assertTrue(out_path.exists())

            wb = openpyxl.load_workbook(out_path, data_only=False)
            self.assertEqual(wb.sheetnames, expected_sheets)

            all_cell_texts = []
            for sname in wb.sheetnames:
                ws = wb[sname]
                self.assertIsNotNone(ws.freeze_panes)
                for row in ws.iter_rows(values_only=True):
                    for val in row:
                        if val is not None:
                            s_val = str(val)
                            all_cell_texts.append(s_val)
                            for err_tok in excel_errors:
                                self.assertNotIn(err_tok, s_val, f"Excel formula error {err_tok} in {sname}: {s_val}")

            # Verify required engineering columns exist across sheets
            ws2_hdrs = [c.value for c in wb["02_Species_&_NIST_Audit"][4]]
            self.assertIn("MW [g/mol]", ws2_hdrs)
            self.assertIn("MW [kg/mol]", ws2_hdrs)

            ws5_hdrs = [c.value for c in wb["05_Axial_Solver_Profile"][4]]
            for col_name in ("Cumul. dP", "k_f", "k_r", "K_ads,NH3", "K_eq (Kp)", "Effectiveness eta", "Total Mass Flow (Formula)"):
                self.assertIn(col_name, ws5_hdrs)

            # Verify live mass conservation formula exists on Tab 5 row 6
            mass_formula = wb["05_Axial_Solver_Profile"]["AE6"].value
            self.assertIsInstance(mass_formula, str)
            self.assertTrue(mass_formula.startswith("="))
            self.assertIn("02_Species_&_NIST_Audit", mass_formula)

        # Also test Flask /api/audit/excel endpoint
        client = flask_app.test_client()
        resp = client.post("/api/audit/excel", data=json.dumps({"temperature": 673.15}), content_type="application/json")
        self.assertEqual(resp.status_code, 200)
        wb_http = openpyxl.load_workbook(io.BytesIO(resp.data), data_only=False)
        self.assertEqual(wb_http.sheetnames, expected_sheets)


if __name__ == "__main__":
    unittest.main(verbosity=2)
