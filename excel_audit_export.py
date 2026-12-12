"""
Production-Grade Multi-Sheet Supervised Audit Workbook (.xlsx) Generator for Sim-Cat.

Produces a formula-driven 5-tab Excel workbook engineered for manual supervised
auditing by chemical engineers:
  1. 01_Audit_Summary_&_Metadata
  2. 02_Species_&_NIST_Audit
  3. 03_Inputs_&_Catalyst_Specs
  4. 04_Kinetics_&_Equilibrium_Trace
  5. 05_Axial_Solver_Profile

Styling conventions:
  - Blue font (#0000FF) for hardcoded numeric/user inputs
  - Black font (#000000) for Excel formulas
  - Frozen header panes and explicit Units rows beneath table headers
  - Auto-fitted column widths with generous padding (prevents ### truncation)
  - Explicit scientific (0.0000E+00) and fixed decimal (0.000) formats
"""

from __future__ import annotations

import io
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from axial_reactor_solver import AxialReactorInputs, solve_nh3_axial_reactor
from nh3_system_config import (
    CatalyticReactionSystemConfig,
    CatalystPelletSpec,
    SolverPhysicsFlags,
    build_default_nh3_system_config,
)
from scripts.nist_data_audit import audit_species_database
from species_registry import NIST_SPECIES_DB, R_UNIVERSAL

SIMCAT_VERSION = "Sim-Cat v1.1 (NH3 Modular Audit Suite)"

# Audit Styling Palette
FONT_HEADER = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
FONT_SUBHEADER = Font(name="Calibri", size=10, bold=True, color="1E293B")
FONT_UNITS = Font(name="Calibri", size=9, italic=True, color="475569")
FONT_INPUT_BLUE = Font(name="Calibri", size=10, bold=False, color="0000FF")
FONT_FORMULA_BLACK = Font(name="Calibri", size=10, bold=False, color="000000")
FONT_FORMULA_BOLD = Font(name="Calibri", size=10, bold=True, color="000000")
FONT_TITLE = Font(name="Calibri", size=14, bold=True, color="0F172A")
FONT_NOTE = Font(name="Calibri", size=9, italic=True, color="64748B")
FONT_PASS = Font(name="Calibri", size=10, bold=True, color="047857")
FONT_WARN = Font(name="Calibri", size=10, bold=True, color="B45309")

FILL_HEADER_NAVY = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
FILL_SECTION = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")
FILL_UNITS = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")
FILL_ZEBRA = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
FILL_SUMMARY = PatternFill(start_color="EFF6FF", end_color="EFF6FF", fill_type="solid")

THIN_GRAY = Side(border_style="thin", color="CBD5E1")
MED_NAVY = Side(border_style="medium", color="1E3A8A")
BORDER_DATA = Border(left=THIN_GRAY, right=THIN_GRAY, top=THIN_GRAY, bottom=THIN_GRAY)
BORDER_HEADER = Border(left=THIN_GRAY, right=THIN_GRAY, top=MED_NAVY, bottom=MED_NAVY)

FMT_SCI = "0.0000E+00"
FMT_DEC3 = "0.000"
FMT_DEC4 = "0.0000"
FMT_DEC6 = "0.000000"
FMT_PCT = "0.0000"
FMT_TEMP = "0.00"
FMT_PRESS = "#,##0.0"


def _autofit_columns(ws: openpyxl.worksheet.worksheet.Worksheet, min_width: int = 12, max_width: int = 44) -> None:
    for col in ws.columns:
        col_letter = get_column_letter(col[0].column)
        longest = 0
        for cell in col:
            val = cell.value
            if val is None:
                continue
            s = str(val)
            if s.startswith("="):
                # Reserve realistic rendered width for formula results
                longest = max(longest, 14)
            else:
                longest = max(longest, len(s))
        ws.column_dimensions[col_letter].width = max(min_width, min(max_width, longest + 5))


def _style_table_header(ws, row_idx: int, headers: List[str], units: Optional[List[str]] = None) -> None:
    for col_idx, text in enumerate(headers, start=1):
        cell = ws.cell(row=row_idx, column=col_idx, value=text)
        cell.font = FONT_HEADER
        cell.fill = FILL_HEADER_NAVY
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = BORDER_HEADER
    ws.row_dimensions[row_idx].height = 26

    if units is not None:
        unit_row = row_idx + 1
        for col_idx, unit_txt in enumerate(units, start=1):
            u_cell = ws.cell(row=unit_row, column=col_idx, value=unit_txt)
            u_cell.font = FONT_UNITS
            u_cell.fill = FILL_UNITS
            u_cell.alignment = Alignment(horizontal="center", vertical="center")
            u_cell.border = BORDER_DATA
        ws.row_dimensions[unit_row].height = 18


def _normalize_payload_to_audit_context(payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Normalizes either a React SimulationResult JSON payload or a raw Python inputs dict
    into a unified audit context containing:
      - inputs_dict (SI units)
      - config (CatalyticReactionSystemConfig)
      - nodes (list of step-by-step axial state dicts)
      - nist_audit (from audit_species_database)
    """
    payload = payload or {}
    raw_inputs = payload.get("inputs", payload) if isinstance(payload, dict) else {}

    enable_pore = bool(raw_inputs.get("enablePoreDiffusion", raw_inputs.get("enable_pore_diffusion", True)))
    enable_pdrop = bool(raw_inputs.get("enablePressureDrop", raw_inputs.get("enable_pressure_drop", True)))
    shape_factor = float(raw_inputs.get("pelletShapeFactor", raw_inputs.get("pellet_shape_factor", 1.0)) or 1.0)
    mean_pore = float(raw_inputs.get("meanPoreDiameterM", raw_inputs.get("mean_pore_diameter_m", 1.0e-8)) or 1.0e-8)
    diff_mode = raw_inputs.get("diffusivityMode", raw_inputs.get("diffusivity_mode", "USER_SUPPLIED"))
    rxn_mode = raw_inputs.get("reactionMode", raw_inputs.get("reaction_mode", "reversible"))
    thermo_strat = raw_inputs.get("thermodynamicStrategy", raw_inputs.get("thermodynamic_strategy", "DYSON_EMPIRICAL_CONSISTENT"))
    eq_method = "NIST_SHOMATE_GIBBS" if thermo_strat == "NIST_FUNDAMENTAL_CONSISTENT" else "DYSON_EMPIRICAL_KP"

    pellet = CatalystPelletSpec(
        particle_diameter_m=float(raw_inputs.get("particleDiameter", raw_inputs.get("particle_diameter_m", 0.00035))),
        pellet_shape_factor=shape_factor,
        pellet_porosity=float(raw_inputs.get("pelletPorosity", raw_inputs.get("pellet_porosity", 0.38))),
        pellet_tortuosity=float(raw_inputs.get("pelletTortuosity", raw_inputs.get("pellet_tortuosity", 3.3))),
        mean_pore_diameter_m=mean_pore,
        catalyst_density_kg_m3=float(raw_inputs.get("catalystDensity", raw_inputs.get("catalyst_density_kg_m3", 2750.0))),
        catalyst_thermal_cond_w_m_k=float(raw_inputs.get("catalystThermalCond", raw_inputs.get("catalyst_thermal_cond_w_m_k", 1.35))),
        diffusivity_mode="BOSANQUET_AUTO" if diff_mode == "BOSANQUET_AUTO" else "USER_SUPPLIED",
        effective_diffusivity_override_m2_s=float(raw_inputs.get("effectiveDiffusivity", raw_inputs.get("effective_diffusivity_m2_s", 2.4e-7))),
    )
    physics = SolverPhysicsFlags(
        reaction_mode=rxn_mode if rxn_mode in ("reversible", "synthesis", "decomposition") else "reversible",
        enable_pore_diffusion=enable_pore,
        enable_pressure_drop=enable_pdrop,
        use_real_gas_eos=True,
    )

    from nh3_system_config import ProprietaryKineticOverrides
    overrides = ProprietaryKineticOverrides(equilibrium_method=eq_method)
    cfg = build_default_nh3_system_config(overrides=overrides, pellet_spec=pellet, physics_flags=physics)

    feed_fracs = raw_inputs.get("feedFractions", {}) or {}
    y_nh3 = float(
        feed_fracs.get("yNH3", feed_fracs.get("yNH3_inlet", raw_inputs.get("reactantMoleFraction", raw_inputs.get("y_nh3_inlet", 0.06))))
    )
    y_inert = float(feed_fracs.get("yInerts", raw_inputs.get("y_inert_inlet", 0.0)))
    rem = max(0.0, 1.0 - y_nh3 - y_inert)
    y_n2 = float(feed_fracs.get("yN2", raw_inputs.get("y_n2_inlet", 0.25 * rem)))
    y_h2 = float(feed_fracs.get("yH2", raw_inputs.get("y_h2_inlet", 0.75 * rem)))

    ax_inputs = AxialReactorInputs(
        temperature_k=float(raw_inputs.get("temperature", raw_inputs.get("temperature_k", 673.15))),
        total_pressure_pa=float(raw_inputs.get("totalPressure", raw_inputs.get("total_pressure_pa", 10000000.0))),
        feed_mass_flow_kg_s=float(raw_inputs.get("feedFlow", raw_inputs.get("feed_mass_flow_kg_s", 1.5e-5))),
        bed_height_m=float(raw_inputs.get("bedHeight", raw_inputs.get("bed_height_m", 0.040))),
        tube_diameter_m=float(raw_inputs.get("tubeDiameter", raw_inputs.get("tube_diameter_m", 0.008))),
        bed_porosity=float(raw_inputs.get("bedPorosity", raw_inputs.get("bed_porosity", 0.40))),
        catalyst_mass_kg=float(raw_inputs.get("catalystMass", raw_inputs.get("catalyst_mass_kg", 0.00025))),
        inert_mass_kg=float(raw_inputs.get("inertMass", raw_inputs.get("inert_mass_kg", 0.00035))),
        inert_density_kg_m3=float(raw_inputs.get("inertDensity", raw_inputs.get("inert_density_kg_m3", 3200.0))),
        wall_temperature_k=raw_inputs.get("wallTemperature", raw_inputs.get("wall_temperature_k")),
        cooling_coefficient_u=float(raw_inputs.get("coolingCoefficientU", raw_inputs.get("cooling_coefficient_u", 280.0))),
        thermal_mode=raw_inputs.get("thermalMode", raw_inputs.get("thermal_mode", "COOLED_WALL")),
        reaction_order=float(raw_inputs.get("reactionOrder", raw_inputs.get("reaction_order", 1.1))),
        y_n2_inlet=y_n2,
        y_h2_inlet=y_h2,
        y_nh3_inlet=y_nh3,
        y_inert_inlet=y_inert,
        pellet=pellet,
        physics=physics,
        overrides=overrides,
    )

    py_sim = solve_nh3_axial_reactor(ax_inputs, steps=int(raw_inputs.get("steps", 60)), config=cfg)

    # If frontend supplied exact axialProfiles with extended trace fields, use them for 1:1 UI parity
    fe_profiles = payload.get("axialProfiles") if isinstance(payload, dict) else None
    if isinstance(fe_profiles, list) and len(fe_profiles) > 1 and "flowN2MolS" in fe_profiles[0]:
        nodes = []
        for pt in fe_profiles:
            nodes.append({
                "z_m": float(pt["z"]),
                "z_normalized": float(pt["zNormalized"]),
                "catalyst_weight_kg": float(pt.get("catalystWeightKg", 0.0)),
                "temperature_k": float(pt["temperature"]),
                "pressure_pa": float(pt["pressure"]),
                "delta_p_pa": float(pt["deltaP"]),
                "conversion": float(pt["conversion"]),
                "y_n2": float(pt["yN2"]),
                "y_h2": float(pt["yH2"]),
                "y_nh3": float(pt["yNH3"]),
                "y_inert": float(pt.get("yInert", 0.0)),
                "p_n2_pa": float(pt.get("pN2Pa", pt["yN2"] * pt["pressure"])),
                "p_h2_pa": float(pt.get("pH2Pa", pt["yH2"] * pt["pressure"])),
                "p_nh3_pa": float(pt.get("pNH3Pa", pt["yNH3"] * pt["pressure"])),
                "flow_n2_mol_s": float(pt["flowN2MolS"]),
                "flow_h2_mol_s": float(pt["flowH2MolS"]),
                "flow_nh3_mol_s": float(pt["flowNH3MolS"]),
                "flow_inert_mol_s": float(pt.get("flowInertMolS", 0.0)),
                "total_mass_flow_kg_s": float(pt.get("totalMassFlowKgS", ax_inputs.feed_mass_flow_kg_s)),
                "gas_density_kg_m3": float(pt.get("gasDensityKgM3", 1.0)),
                "gas_viscosity_pa_s": float(pt.get("gasViscosityPaS", 2e-5)),
                "superficial_velocity_m_s": float(pt.get("superficialVelocityMS", 0.0)),
                "mass_flux_g_kg_m2_s": float(pt.get("massFluxKgM2S", 0.0)),
                "k_f": float(pt.get("kfValue", 0.0)),
                "k_r": float(pt.get("krValue", 0.0)),
                "k_ads_nh3": float(pt.get("kAdsNH3", 0.0)),
                "k_ads_n2": float(pt.get("kAdsN2", 0.0)),
                "k_ads_h2": float(pt.get("kAdsH2", 0.0)),
                "k_eq_kp_atm": float(pt.get("keqKpAtm", 0.0)),
                "r_intrinsic_mol_kg_s": float(pt.get("rIntrinsicMolKgS", pt["reactionRate"])),
                "thiele_modulus": float(pt.get("thieleModulus", 0.0)),
                "weisz_prater": float(pt.get("weiszPrater", 0.0)),
                "effectiveness_factor": float(pt["effectiveness"]),
                "r_effective_mol_kg_s": float(pt["reactionRate"]),
                "equilibrium_conversion": float(pt.get("equilibriumConversion", 0.0)),
            })
    else:
        nodes = py_sim["nodes"]

    nist_audit = audit_species_database(n_species=6, m_temps=4, seed=42)

    return {
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "ax_inputs": ax_inputs,
        "config": cfg,
        "nodes": nodes,
        "consistency": py_sim["thermodynamic_consistency"],
        "nist_audit": nist_audit,
        "overall_status": payload.get("overallStatus", py_sim["status"]),
    }


def generate_audit_workbook(payload: Optional[Dict[str, Any]] = None) -> openpyxl.Workbook:
    """Builds the complete 5-sheet supervised audit openpyxl.Workbook."""
    ctx = _normalize_payload_to_audit_context(payload)
    ax_in: AxialReactorInputs = ctx["ax_inputs"]
    cfg: CatalyticReactionSystemConfig = ctx["config"]
    nodes: List[Dict[str, Any]] = ctx["nodes"]
    consistency: Dict[str, Any] = ctx["consistency"]
    nist_audit: Dict[str, Any] = ctx["nist_audit"]

    wb = openpyxl.Workbook()
    # Remove default sheet after creating named sheets
    default_ws = wb.active

    ws1 = wb.create_sheet(title="01_Audit_Summary_&_Metadata")
    ws2 = wb.create_sheet(title="02_Species_&_NIST_Audit")
    ws3 = wb.create_sheet(title="03_Inputs_&_Catalyst_Specs")
    ws4 = wb.create_sheet(title="04_Kinetics_&_Equilibrium_Trace")
    ws5 = wb.create_sheet(title="05_Axial_Solver_Profile")
    wb.remove(default_ws)

    # =========================================================================
    # TAB 2: 02_Species_&_NIST_Audit (populate first so cell coords are fixed)
    # =========================================================================
    ws2["A1"] = "SIM-CAT SPECIES THERMOCHEMICAL DATABASE & NIST SRD 69 AUDIT"
    ws2["A1"].font = FONT_TITLE
    ws2["A2"] = "Legend: Blue = Reference/Input Constants | Black = Derived / Audited Outputs"
    ws2["A2"].font = FONT_NOTE

    sp_headers = [
        "Species ID", "Name", "Formula", "CAS Number",
        "MW [g/mol]", "MW [kg/mol]", "Stoich Coeff nu_i",
        "dHf_298 [J/mol]", "S_298 [J/(mol*K)]", "Tc [K]", "Pc [Pa]", "omega [-]",
        "LJ sigma [A]", "LJ eps/kB [K]",
        "Shomate t_min", "Shomate t_max", "Shomate A", "Shomate B", "Shomate C",
        "Shomate D", "Shomate E", "Shomate F", "Shomate G", "Shomate H",
        "NIST Audit Status", "Max Rel Error [%]", "Reference Source",
    ]
    sp_units = [
        "[-]", "[-]", "[-]", "[-]",
        "g/mol", "kg/mol", "[-]",
        "J/mol", "J/(mol*K)", "K", "Pa", "[-]",
        "Angstrom", "K",
        "K", "K", "-", "-", "-",
        "-", "-", "-", "-", "-",
        "PASS/FAIL", "%", "Source",
    ]
    _style_table_header(ws2, 4, sp_headers, sp_units)

    species_order = ["N2", "H2", "NH3", "Ar", "CH4", "He"]
    species_mw_kg_row_map: Dict[str, int] = {}
    audit_by_sp: Dict[str, List[Dict[str, Any]]] = {}
    for chk in nist_audit["checks"]:
        audit_by_sp.setdefault(chk["species_id"], []).append(chk)

    for idx, sp_id in enumerate(species_order):
        r = 6 + idx
        sp = NIST_SPECIES_DB[sp_id]
        sh = sp.shomate_gas
        nu_i = cfg.stoichiometry.get(sp_id, 0.0)
        sp_checks = audit_by_sp.get(sp_id, [])
        sp_pass = all(c["passed"] for c in sp_checks) if sp_checks else True
        max_err = max((c["rel_error_pct"] for c in sp_checks), default=0.0)
        species_mw_kg_row_map[sp_id] = r

        row_vals = [
            sp.species_id, sp.name, sp.chemical_formula, sp.casNumber if hasattr(sp, "casNumber") else sp.cas_number,
            sp.molar_mass_g_mol, f"=E{r}/1000", nu_i,
            sp.standard_enthalpy_formation_298_j_mol, sp.standard_entropy_298_j_mol_k,
            sp.critical_temperature_k, sp.critical_pressure_pa, sp.acentric_factor,
            sp.lennard_jones_sigma_angstrom, sp.lennard_jones_epsilon_k,
            sh.t_min, sh.t_max, sh.A, sh.B, sh.C, sh.D, sh.E, sh.F, sh.G, sh.H,
            "PASS" if sp_pass else "FAIL", max_err, sp.provenance_source,
        ]
        for c_idx, val in enumerate(row_vals, start=1):
            cell = ws2.cell(row=r, column=c_idx, value=val)
            cell.border = BORDER_DATA
            if isinstance(val, str) and val.startswith("="):
                cell.font = FONT_FORMULA_BLACK
            elif c_idx in (5, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24):
                cell.font = FONT_INPUT_BLUE
            elif c_idx == 25:
                cell.font = FONT_PASS if sp_pass else FONT_WARN
            else:
                cell.font = FONT_FORMULA_BLACK

            if c_idx == 5:
                cell.number_format = FMT_DEC3
            elif c_idx == 6:
                cell.number_format = FMT_DEC6
            elif c_idx in (11,):
                cell.number_format = FMT_SCI
            elif c_idx in (17, 18, 19, 20, 21, 22, 23, 24):
                cell.number_format = FMT_DEC6
            elif c_idx == 26:
                cell.number_format = FMT_PCT

    # Stoichiometric mass balance check row on Tab 2
    stoich_chk_row = 6 + len(species_order) + 1
    ws2.cell(row=stoich_chk_row, column=1, value="Stoichiometric Mass Conservation Check (sum nu_i * MW_i)").font = FONT_SUBHEADER
    ws2.cell(row=stoich_chk_row, column=6, value="=SUMPRODUCT(F6:F11,G6:G11)").font = FONT_FORMULA_BOLD
    ws2.cell(row=stoich_chk_row, column=6).number_format = FMT_SCI
    ws2.cell(row=stoich_chk_row, column=7, value="kg/mol_rxn (must be ~0)").font = FONT_NOTE
    ws2.freeze_panes = "E6"
    _autofit_columns(ws2)

    # =========================================================================
    # TAB 3: 03_Inputs_&_Catalyst_Specs
    # =========================================================================
    ws3["A1"] = "SIM-CAT OPERATING INPUTS, REACTOR GEOMETRY & CATALYST PELLET SPECIFICATIONS"
    ws3["A1"].font = FONT_TITLE
    ws3["A2"] = "Legend: Blue = User-Defined Hardcoded Inputs | Black = Formula-Derived Quantities"
    ws3["A2"].font = FONT_NOTE

    _style_table_header(
        ws3, 4,
        ["Category", "Parameter Name", "Symbol", "Value", "Units", "Description / Engineering Notes"],
        ["[-]", "[-]", "[-]", "Value", "SI / Eng", "Traceability"],
    )

    # Track row indices for cross-sheet references
    inputs_rows: List[tuple] = [
        ("Operating", "Inlet Bed Temperature", "T_0", ax_in.temperature_k, "K", "Feed gas temperature entering packed bed", True, FMT_TEMP),
        ("Operating", "Inlet Total Pressure", "P_0", ax_in.total_pressure_pa, "Pa", "Absolute pressure at reactor inlet z = 0", True, FMT_PRESS),
        ("Operating", "Total Feed Mass Flow Rate", "m_dot", ax_in.feed_mass_flow_kg_s, "kg/s", "Conserved total mass flow across reactor", True, FMT_SCI),
        ("Operating", "Inlet Wall / Coolant Temperature", "T_wall", ax_in.wall_temperature_k if ax_in.wall_temperature_k is not None else max(ax_in.temperature_k - 15.0, 350.0), "K", "Cooling jacket / bath temperature", True, FMT_TEMP),
        ("Operating", "Overall Wall Heat Transfer Coeff", "U", ax_in.cooling_coefficient_u, "W/(m^2*K)", "Wall heat removal coefficient", True, FMT_DEC3),
        ("Operating", "Thermal Boundary Regime", "Mode_T", ax_in.thermal_mode, "[-]", "COOLED_WALL, ISOTHERMAL, or ADIABATIC", True, "@"),
        ("Feed", "Inlet N2 Mole Fraction", "y_N2,0", ax_in.y_n2_inlet, "[-]", "Dry/wet feed N2 mole fraction", True, FMT_DEC4),
        ("Feed", "Inlet H2 Mole Fraction", "y_H2,0", ax_in.y_h2_inlet, "[-]", "Feed H2 mole fraction", True, FMT_DEC4),
        ("Feed", "Inlet NH3 Mole Fraction", "y_NH3,0", ax_in.y_nh3_inlet, "[-]", "Feed NH3 mole fraction", True, FMT_DEC4),
        ("Feed", "Inlet Inert (Ar) Mole Fraction", "y_Inert,0", ax_in.y_inert_inlet, "[-]", "Feed inert mole fraction", True, FMT_DEC4),
        ("Feed", "Feed Mole Fraction Sum Check", "sum(y_i,0)", "=SUM(D12:D15)", "[-]", "Must equal 1.0000", False, FMT_DEC4),
        ("Geometry", "Packed Bed Length", "L", ax_in.bed_height_m, "m", "Active catalyst bed height", True, FMT_DEC4),
        ("Geometry", "Reactor Tube Inner Diameter", "D_t", ax_in.tube_diameter_m, "m", "Tubular reactor internal diameter", True, FMT_DEC4),
        ("Geometry", "Bed Cross-Sectional Area", "A_bed", "=PI()/4*(D18^2)", "m^2", "Calculated pi * D_t^2 / 4", False, FMT_SCI),
        ("Geometry", "Bed Void Fraction (Porosity)", "eps_b", ax_in.bed_porosity, "[-]", "Inter-particle voidage in packed bed", True, FMT_DEC3),
        ("Geometry", "Superficial Mass Flux", "G", "=D8/D19", "kg/(m^2*s)", "Calculated m_dot / A_bed", False, FMT_DEC4),
        ("Catalyst", "Catalyst Pellet Diameter", "d_p", ax_in.pellet.particle_diameter_m, "m", "Characteristic catalyst particle diameter", True, FMT_SCI),
        ("Catalyst", "Pellet Shape Factor (Sphericity)", "psi", ax_in.pellet.pellet_shape_factor, "[-]", "1.0 = sphere; <1.0 for extrudates/cylinders", True, FMT_DEC3),
        ("Catalyst", "Pellet Internal Porosity", "eps_p", ax_in.pellet.pellet_porosity, "[-]", "Intraparticle void fraction", True, FMT_DEC3),
        ("Catalyst", "Pellet Tortuosity", "tau_p", ax_in.pellet.pellet_tortuosity, "[-]", "Intraparticle pore tortuosity factor", True, FMT_DEC3),
        ("Catalyst", "Mean Pore Diameter", "d_pore", ax_in.pellet.mean_pore_diameter_m, "m", "Used in Bosanquet Knudsen diffusion", True, FMT_SCI),
        ("Catalyst", "Catalyst Pellet Density", "rho_cat", ax_in.pellet.catalyst_density_kg_m3, "kg/m^3", "Pellet skeletal/envelope density", True, FMT_DEC3),
        ("Catalyst", "Active Catalyst Mass", "W_cat", ax_in.catalyst_mass_kg, "kg", "Loaded active catalyst mass", True, FMT_SCI),
        ("Catalyst", "Inert Diluent (SiC) Mass", "W_inert", ax_in.inert_mass_kg, "kg", "Loaded inert bed diluent mass", True, FMT_SCI),
        ("Catalyst", "Diffusivity Evaluation Mode", "Mode_Deff", ax_in.pellet.diffusivity_mode, "[-]", "BOSANQUET_AUTO or USER_SUPPLIED", True, "@"),
        ("Toggles", "Pore Diffusion Resistance (eta)", "enable_eta", "ON" if ax_in.physics.enable_pore_diffusion else "OFF", "bool", "ON = Thiele/effectiveness eta<1; OFF = eta=1", True, "@"),
        ("Toggles", "Ergun Axial Pressure Drop", "enable_dP", "ON" if ax_in.physics.enable_pressure_drop else "OFF", "bool", "ON = coupled Ergun dP/dz; OFF = isobaric", True, "@"),
        ("Toggles", "Reaction Direction Mode", "rxn_mode", ax_in.physics.reaction_mode, "[-]", "reversible, synthesis, or decomposition", True, "@"),
    ]

    p0_cell_ref = "D7"
    m_dot_cell_ref = "D8"
    for offset, (cat, name, sym, val, unit, desc, is_input, num_fmt) in enumerate(inputs_rows):
        r = 6 + offset
        vals = [cat, name, sym, val, unit, desc]
        for c_idx, v in enumerate(vals, start=1):
            cell = ws3.cell(row=r, column=c_idx, value=v)
            cell.border = BORDER_DATA
            if c_idx == 4:
                cell.font = FONT_INPUT_BLUE if is_input else FONT_FORMULA_BLACK
                cell.number_format = num_fmt
            else:
                cell.font = FONT_FORMULA_BLACK
    ws3.freeze_panes = "A6"
    _autofit_columns(ws3)

    # =========================================================================
    # TAB 4: 04_Kinetics_&_Equilibrium_Trace
    # =========================================================================
    ws4["A1"] = "DECOUPLED KINETICS, ADSORPTION EQUILIBRIUM & THERMODYNAMIC CONSISTENCY AUDIT"
    ws4["A1"].font = FONT_TITLE
    ws4["A2"] = "Parameter Classes: (1) Rate Constants k_f, k_r | (2) Adsorption K_ads,i | (3) Overall Equilibrium K_eq"
    ws4["A2"].font = FONT_NOTE

    _style_table_header(
        ws4, 4,
        ["Parameter Class", "Parameter / Species", "Value / A / K0", "Units (Pre-exp / Basis)", "Activation E_a / dH_ads", "Energy Units", "Exponent / Power", "Placeholder?", "Reference / Notes"],
        ["Class", "Identifier", "Numeric", "Basis Tag", "Numeric", "Units", "[-]", "Flag", "Source"],
    )

    kf = cfg.forward_rate
    kr = cfg.reverse_rate
    k_nh3 = cfg.adsorption_constants["NH3"]
    k_n2 = cfg.adsorption_constants["N2"]
    k_h2 = cfg.adsorption_constants["H2"]
    eq_sp = cfg.equilibrium_spec

    param_rows = [
        ("1. Rate Constant (k_f)", kf.name, kf.pre_exponential_A, kf.pre_exponential_units, kf.activation_energy_j_mol, "J/mol", kf.temperature_exponent_beta, str(kf.is_proprietary_placeholder), kf.reference_source),
        ("1. Rate Constant (k_r)", kr.name, kr.pre_exponential_A, kr.pre_exponential_units, kr.activation_energy_j_mol, "J/mol", kr.temperature_exponent_beta, str(kr.is_proprietary_placeholder), kr.reference_source),
        ("2. Adsorption (K_ads,NH3)", "NH3", k_nh3.K0, k_nh3.basis, k_nh3.delta_H_ads_j_mol, "J/mol", k_nh3.exponent, str(k_nh3.is_proprietary_placeholder), k_nh3.reference_source),
        ("2. Adsorption (K_ads,N2)", "N2", k_n2.K0, k_n2.basis, k_n2.delta_H_ads_j_mol, "J/mol", k_n2.exponent, str(k_n2.is_proprietary_placeholder), k_n2.reference_source),
        ("2. Adsorption (K_ads,H2)", "H2", k_h2.K0, k_h2.basis, k_h2.delta_H_ads_j_mol, "J/mol", k_h2.exponent, str(k_h2.is_proprietary_placeholder), k_h2.reference_source),
        ("3. Equilibrium (K_eq)", eq_sp.method, R_UNIVERSAL, "R [J/(mol*K)]", eq_sp.stoichiometric_power_to_kf_kr, "Power p", cfg.physics_flags.thermodynamic_consistency_tolerance, "False", eq_sp.reference_source),
    ]
    # Note row indices:
    # Row 6 = k_f (A in C6, Ea in E6)
    # Row 7 = k_r (A in C7, Ea in E7)
    # Row 8 = K_NH3 (K0 in C8, dH in E8)
    # Row 9 = K_N2 (K0 in C9, dH in E9)
    # Row 10 = K_H2 (K0 in C10, dH in E10)
    # Row 11 = Eq meta (R in C11, power p in E11, tol in G11)
    for idx, p_row in enumerate(param_rows):
        r = 6 + idx
        for c_idx, val in enumerate(p_row, start=1):
            cell = ws4.cell(row=r, column=c_idx, value=val)
            cell.border = BORDER_DATA
            cell.font = FONT_INPUT_BLUE if c_idx in (3, 5, 7) else FONT_FORMULA_BLACK
            if c_idx == 3:
                cell.number_format = FMT_SCI if abs(float(val)) > 100 or abs(float(val)) < 0.01 else FMT_DEC4
            elif c_idx == 5:
                cell.number_format = FMT_DEC3 if abs(float(val)) < 10 else "#,##0.0"

    # Section B: Temperature-dependent audit trace with LIVE Excel formulas
    trace_hdr_row = 14
    ws4.cell(row=13, column=1, value="Temperature-Dependent Trace & Live Formula Thermodynamic Consistency Audit").font = FONT_SUBHEADER
    trace_headers = [
        "Temperature T", "k_f(T) [Formula]", "k_r(T) [Formula]",
        "K_NH3(T) [Formula]", "K_N2(T) [Formula]", "K_H2(T) [Formula]",
        "K_eq NIST Shomate", "K_eq Dyson Emp", "(k_f / k_r)^p [Formula]",
        "Consistency Diff [%]", "Consistency Status",
    ]
    trace_units = [
        "K", kf.pre_exponential_units, kr.pre_exponential_units,
        k_nh3.basis, k_n2.basis, k_h2.basis,
        "atm^-1", "atm^-1", "atm^-1",
        "%", "PASS/WARN",
    ]
    _style_table_header(ws4, trace_hdr_row, trace_headers, trace_units)

    trace_temps = sorted(set([573.15, 623.15, round(ax_in.temperature_k, 2), 673.15, 723.15, 773.15, 823.15, 873.15]))
    for i, t_val in enumerate(trace_temps):
        r = trace_hdr_row + 2 + i
        eq_eval = eq_sp.evaluate_kp_half_rxn_atm(t_val)
        active_eq_col = "G" if eq_sp.method == "NIST_SHOMATE_GIBBS" else "H"
        vals = [
            t_val,
            f"=$C$6*EXP(-$E$6/($C$11*A{r}))",
            f"=$C$7*EXP(-$E$7/($C$11*A{r}))",
            f"=$C$8*EXP(-$E$8/($C$11*A{r}))",
            f"=$C$9*EXP(-$E$9/($C$11*A{r}))",
            f"=$C$10*EXP(-$E$10/($C$11*A{r}))",
            eq_eval["kp_nist_atm_inv"],
            eq_eval["kp_dyson_atm_inv"],
            f"=(B{r}/C{r})^$E$11",
            f"=ABS(I{r}-{active_eq_col}{r})/MAX(ABS({active_eq_col}{r}),1E-30)*100",
            f'=IF(J{r}<=$G$11*100,"PASS","WARNING")',
        ]
        for c_idx, v in enumerate(vals, start=1):
            cell = ws4.cell(row=r, column=c_idx, value=v)
            cell.border = BORDER_DATA
            if isinstance(v, str) and v.startswith("="):
                cell.font = FONT_FORMULA_BLACK
            elif c_idx == 1:
                cell.font = FONT_INPUT_BLUE
            else:
                cell.font = FONT_INPUT_BLUE
            if c_idx == 1:
                cell.number_format = FMT_TEMP
            elif c_idx in (2, 3, 4, 5, 6, 7, 8, 9):
                cell.number_format = FMT_SCI
            elif c_idx == 10:
                cell.number_format = FMT_PCT
    ws4.freeze_panes = "B16"
    _autofit_columns(ws4)

    # =========================================================================
    # TAB 5: 05_Axial_Solver_Profile
    # =========================================================================
    ws5["A1"] = "STEP-BY-STEP 1D AXIAL REACTOR SOLVER PROFILE & LIVE MASS CONSERVATION TRACE"
    ws5["A1"].font = FONT_TITLE
    ws5["A2"] = "Includes local hydrodynamics, Ergun dP, decoupled k_f/k_r/K_ads/K_eq, Thiele/eta, and live Excel mass conservation."
    ws5["A2"].font = FONT_NOTE

    ax_headers = [
        "Node", "z", "z / L", "Cat Weight W",
        "Temp T", "Pressure P", "Cumul. dP",
        "Density rho_g", "Viscosity mu_g", "Sup. Vel u", "Mass Flux G",
        "F_N2", "F_H2", "F_NH3", "F_Inert",
        "p_N2", "p_H2", "p_NH3",
        "k_f", "k_r", "K_ads,NH3", "K_ads,N2", "K_ads,H2", "K_eq (Kp)",
        "r_intrinsic", "Thiele phi", "Effectiveness eta", "r_effective",
        "Conversion X", "Equil Conv X_eq",
        "Total Mass Flow (Formula)", "Mass Balance Err [%]",
    ]
    ax_units = [
        "#", "m", "-", "kg",
        "K", "Pa", "Pa",
        "kg/m^3", "Pa*s", "m/s", "kg/(m^2*s)",
        "mol/s", "mol/s", "mol/s", "mol/s",
        "Pa", "Pa", "Pa",
        kf.pre_exponential_units, kr.pre_exponential_units, k_nh3.basis, k_n2.basis, k_h2.basis, "atm^-1",
        "mol/(kg*s)", "-", "-", "mol/(kg*s)",
        "-", "-",
        "kg/s", "%",
    ]
    _style_table_header(ws5, 4, ax_headers, ax_units)

    # Column reference helpers on Tab 2 for MW [kg/mol]:
    # N2 -> '02_Species_&_NIST_Audit'!$F$6
    # H2 -> '02_Species_&_NIST_Audit'!$F$7
    # NH3 -> '02_Species_&_NIST_Audit'!$F$8
    # Ar -> '02_Species_&_NIST_Audit'!$F$9
    mw_n2_ref = f"'02_Species_&_NIST_Audit'!$F${species_mw_kg_row_map['N2']}"
    mw_h2_ref = f"'02_Species_&_NIST_Audit'!$F${species_mw_kg_row_map['H2']}"
    mw_nh3_ref = f"'02_Species_&_NIST_Audit'!$F${species_mw_kg_row_map['NH3']}"
    mw_ar_ref = f"'02_Species_&_NIST_Audit'!$F${species_mw_kg_row_map['Ar']}"

    first_data_row = 6
    for i, nd in enumerate(nodes):
        r = first_data_row + i
        # Columns:
        # A=Node, B=z, C=z/L, D=W, E=T, F=P, G=dP(formula), H=rho, I=mu, J=u(formula), K=G,
        # L=F_N2, M=F_H2, N=F_NH3, O=F_Inert, P=p_N2(formula), Q=p_H2(formula), R=p_NH3(formula),
        # S=kf, T=kr, U=K_NH3, V=K_N2, W=K_H2, X=K_eq,
        # Y=r_int, Z=phi, AA=eta, AB=r_eff(formula), AC=X, AD=X_eq,
        # AE=Total Mass Flow(formula), AF=Mass Err %(formula)
        row_vals = [
            i, nd["z_m"], nd["z_normalized"], nd["catalyst_weight_kg"],
            nd["temperature_k"], nd["pressure_pa"], f"=$F$6-F{r}",
            nd["gas_density_kg_m3"], nd["gas_viscosity_pa_s"], f"=K{r}/MAX(H{r},1E-6)", nd["mass_flux_g_kg_m2_s"],
            nd["flow_n2_mol_s"], nd["flow_h2_mol_s"], nd["flow_nh3_mol_s"], nd["flow_inert_mol_s"],
            f"=L{r}/MAX(SUM(L{r}:O{r}),1E-18)*F{r}",
            f"=M{r}/MAX(SUM(L{r}:O{r}),1E-18)*F{r}",
            f"=N{r}/MAX(SUM(L{r}:O{r}),1E-18)*F{r}",
            nd["k_f"], nd["k_r"], nd["k_ads_nh3"], nd["k_ads_n2"], nd["k_ads_h2"], nd["k_eq_kp_atm"],
            nd["r_intrinsic_mol_kg_s"], nd["thiele_modulus"], nd["effectiveness_factor"], f"=Y{r}*AA{r}",
            nd["conversion"], nd["equilibrium_conversion"],
            f"=L{r}*{mw_n2_ref}+M{r}*{mw_h2_ref}+N{r}*{mw_nh3_ref}+O{r}*{mw_ar_ref}",
            f"=ABS(AE{r}-$AE$6)/MAX($AE$6,1E-18)*100",
        ]
        for c_idx, val in enumerate(row_vals, start=1):
            cell = ws5.cell(row=r, column=c_idx, value=val)
            cell.border = BORDER_DATA
            is_formula = isinstance(val, str) and val.startswith("=")
            cell.font = FONT_FORMULA_BLACK if is_formula else FONT_INPUT_BLUE
            if i % 2 == 1:
                cell.fill = FILL_ZEBRA

            if c_idx in (2, 3, 26, 27, 29, 30):
                cell.number_format = FMT_DEC4
            elif c_idx in (5,):
                cell.number_format = FMT_TEMP
            elif c_idx in (6, 7, 16, 17, 18):
                cell.number_format = FMT_PRESS
            elif c_idx in (4, 9, 10, 11, 12, 13, 14, 15, 19, 20, 21, 22, 23, 24, 25, 28, 31):
                cell.number_format = FMT_SCI
            elif c_idx == 8:
                cell.number_format = FMT_DEC3
            elif c_idx == 32:
                cell.number_format = FMT_SCI

    last_data_row = first_data_row + len(nodes) - 1
    summary_row = last_data_row + 1
    ws5.cell(row=summary_row, column=1, value="OUTLET / MAX AUDIT").font = FONT_FORMULA_BOLD
    ws5.cell(row=summary_row, column=5, value=f"=MAX(E{first_data_row}:E{last_data_row})").font = FONT_FORMULA_BOLD
    ws5.cell(row=summary_row, column=5).number_format = FMT_TEMP
    ws5.cell(row=summary_row, column=7, value=f"=G{last_data_row}").font = FONT_FORMULA_BOLD
    ws5.cell(row=summary_row, column=7).number_format = FMT_PRESS
    ws5.cell(row=summary_row, column=27, value=f"=MIN(AA{first_data_row}:AA{last_data_row})").font = FONT_FORMULA_BOLD
    ws5.cell(row=summary_row, column=27).number_format = FMT_DEC4
    ws5.cell(row=summary_row, column=29, value=f"=AC{last_data_row}").font = FONT_FORMULA_BOLD
    ws5.cell(row=summary_row, column=29).number_format = FMT_DEC4
    ws5.cell(row=summary_row, column=31, value=f"=AE{last_data_row}").font = FONT_FORMULA_BOLD
    ws5.cell(row=summary_row, column=31).number_format = FMT_SCI
    ws5.cell(row=summary_row, column=32, value=f"=MAX(AF{first_data_row}:AF{last_data_row})").font = FONT_FORMULA_BOLD
    ws5.cell(row=summary_row, column=32).number_format = FMT_SCI

    ws5.freeze_panes = "D6"
    _autofit_columns(ws5)

    # =========================================================================
    # TAB 1: 01_Audit_Summary_&_Metadata (live formulas linking Tabs 2-5)
    # =========================================================================
    ws1["A1"] = "SIM-CAT SUPERVISED ENGINEERING AUDIT SUMMARY & METADATA"
    ws1["A1"].font = FONT_TITLE
    ws1["A2"] = "Traceable workbook for Ammonia (NH3) fixed-bed catalytic simulation. Blue = static/metadata | Black = live Excel formulas."
    ws1["A2"].font = FONT_NOTE

    _style_table_header(
        ws1, 4,
        ["Audit Section", "Item / Metric", "Value / Formula", "Units / Status", "Notes & Traceability"],
        ["Category", "Field", "Value", "Units", "Audit Trail"],
    )

    summary_rows = [
        ("Metadata", "Simulation Audit Timestamp", ctx["timestamp"], "UTC", "Generated on export"),
        ("Metadata", "Sim-Cat Engine Version", SIMCAT_VERSION, "-", "Coupled RK4 + PR-EOS + Ergun + Thiele"),
        ("Metadata", "Active Reaction System", cfg.system_name, "-", cfg.reaction_equation),
        ("Metadata", "Reaction Direction Mode", ax_in.physics.reaction_mode, "-", "From 03_Inputs_&_Catalyst_Specs"),
        ("Physics Toggles", "Catalyst Size Effect (Pore Diffusion eta)", "ON" if ax_in.physics.enable_pore_diffusion else "OFF", "bool", "ON = Thiele/eta scaling active; OFF = eta=1.0"),
        ("Physics Toggles", "Ergun Axial Pressure Drop (dP/dz)", "ON" if ax_in.physics.enable_pressure_drop else "OFF", "bool", "ON = coupled Ergun dP/dz; OFF = isobaric"),
        ("Physics Toggles", "Axial Integration Nodes", len(nodes), "nodes", "Discretization grid on Tab 05"),
        ("Balance Closure", "Inlet Total Mass Flow (sum F_i*MW_i)", f"='05_Axial_Solver_Profile'!AE{first_data_row}", "kg/s", "Live Excel formula from Tab 05 inlet"),
        ("Balance Closure", "Outlet Total Mass Flow (sum F_i*MW_i)", f"='05_Axial_Solver_Profile'!AE{last_data_row}", "kg/s", "Live Excel formula from Tab 05 outlet"),
        ("Balance Closure", "Max Mass Conservation Error Across Bed", f"='05_Axial_Solver_Profile'!AF{summary_row}", "%", "Must be < 1.0E-6 %"),
        ("Balance Closure", "Mass Balance Closure Status", f'=IF(C15<=1E-6,"PASS","CHECK")', "PASS/CHECK", "Automated threshold check (1e-6 %)"),
        ("Elemental Check", "Inlet N-Atom Molar Flow (2*F_N2 + F_NH3)", f"=2*'05_Axial_Solver_Profile'!L{first_data_row}+'05_Axial_Solver_Profile'!N{first_data_row}", "mol_N/s", "Total nitrogen atoms entering"),
        ("Elemental Check", "Outlet N-Atom Molar Flow (2*F_N2 + F_NH3)", f"=2*'05_Axial_Solver_Profile'!L{last_data_row}+'05_Axial_Solver_Profile'!N{last_data_row}", "mol_N/s", "Total nitrogen atoms leaving"),
        ("Elemental Check", "N-Atom Balance Error", "=ABS(C18-C17)/MAX(C17,1E-18)*100", "%", "Live elemental nitrogen closure"),
        ("Kinetics Audit", "Thermodynamic Consistency Check (Inlet T)", consistency["severity"], "-", consistency["message"]),
        ("NIST Data Audit", "NIST Database Verification Summary", "PASS" if nist_audit["overall_passed"] else "FAIL", f"{nist_audit['passed_checks']}/{nist_audit['total_checks']} passed", "From automated NIST SRD 69 audit"),
        ("KPI Summary", "Outlet Fractional Conversion (X_N2)", f"='05_Axial_Solver_Profile'!AC{last_data_row}", "[-]", "From Tab 05 outlet"),
        ("KPI Summary", "Total Reactor Pressure Drop (Delta P)", f"='05_Axial_Solver_Profile'!G{last_data_row}", "Pa", "From Tab 05 outlet"),
        ("KPI Summary", "Minimum Effectiveness Factor (eta_min)", f"='05_Axial_Solver_Profile'!AA{summary_row}", "[-]", "Minimum eta along bed"),
        ("KPI Summary", "Peak Bed Temperature (T_max)", f"='05_Axial_Solver_Profile'!E{summary_row}", "K", "Maximum T along bed"),
    ]

    for idx, (sec, item, val, unit, note) in enumerate(summary_rows):
        r = 6 + idx
        row_cells = [sec, item, val, unit, note]
        for c_idx, v in enumerate(row_cells, start=1):
            cell = ws1.cell(row=r, column=c_idx, value=v)
            cell.border = BORDER_DATA
            is_formula = isinstance(v, str) and v.startswith("=")
            if c_idx == 3:
                cell.font = FONT_FORMULA_BOLD if is_formula else FONT_INPUT_BLUE
                if is_formula:
                    if "Mass Flow" in item or "Error" in item or "Atom" in item:
                        cell.number_format = FMT_SCI
                    elif "Conversion" in item or "Effectiveness" in item:
                        cell.number_format = FMT_DEC4
                    elif "Pressure" in item:
                        cell.number_format = FMT_PRESS
                    elif "Temperature" in item:
                        cell.number_format = FMT_TEMP
            else:
                cell.font = FONT_FORMULA_BLACK

    ws1.freeze_panes = "A6"
    _autofit_columns(ws1)

    return wb


def export_audit_workbook_bytes(payload: Optional[Dict[str, Any]] = None) -> bytes:
    wb = generate_audit_workbook(payload)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()


def export_audit_workbook_file(output_path: Path, payload: Optional[Dict[str, Any]] = None) -> Path:
    wb = generate_audit_workbook(payload)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(output_path))
    return output_path
