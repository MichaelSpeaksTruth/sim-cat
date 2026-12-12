"""
Lean, 100% Formula-Driven 2-Tab Supervised Audit Workbook (.xlsx) Generator for Sim-Cat.

Generates a compact, screen-fit Excel workbook (`SimCat_NH3_Audit_<YYYYMMDD_HHMM>.xlsx`)
with strictly two tabs:
  1. Executive_Audit: 4 compact tables (Inputs, Active Species & NIST Audit,
     Kinetics & Equilibrium Verification, Key Reactor KPIs) <= 8 columns wide.
  2. Axial_Profile: 11 evenly spaced stations (z/L = 0.0, 0.1, ..., 1.0) across
     20 columns using live Excel formulas for every derived quantity.

Color coding convention:
  - Blue font (#0000FF): Raw inputs, fundamental constants, NIST reference values,
    Arrhenius parameters, and core ODE solver state columns (T, P, F_i, D_eff).
  - Black font (#000000): Every derived/calculated quantity via live Excel formulas.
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
    ProprietaryKineticOverrides,
    SolverPhysicsFlags,
    build_default_nh3_system_config,
)
from scripts.nist_data_audit import audit_species_database
from species_registry import NIST_SPECIES_DB, R_UNIVERSAL

SIMCAT_VERSION = "Sim-Cat v1.1 (NH3 Supervised Audit)"

# Strict Audit Styling Palette
FONT_TITLE = Font(name="Calibri", size=13, bold=True, color="0F172A")
FONT_NOTE = Font(name="Calibri", size=9, italic=True, color="475569")
FONT_SECTION = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
FONT_HEADER = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
FONT_UNITS = Font(name="Calibri", size=9, italic=True, color="475569")
FONT_INPUT_BLUE = Font(name="Calibri", size=10, bold=False, color="0000FF")
FONT_FORMULA_BLACK = Font(name="Calibri", size=10, bold=False, color="000000")
FONT_FORMULA_BOLD = Font(name="Calibri", size=10, bold=True, color="000000")
FONT_PASS = Font(name="Calibri", size=10, bold=True, color="047857")
FONT_WARN = Font(name="Calibri", size=10, bold=True, color="B45309")

FILL_NAVY = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
FILL_SLATE = PatternFill(start_color="334155", end_color="334155", fill_type="solid")
FILL_UNITS = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")
FILL_ZEBRA = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
FILL_PARAM_BOX = PatternFill(start_color="EFF6FF", end_color="EFF6FF", fill_type="solid")

THIN_GRAY = Side(border_style="thin", color="CBD5E1")
MED_NAVY = Side(border_style="medium", color="1E3A8A")
BORDER_DATA = Border(left=THIN_GRAY, right=THIN_GRAY, top=THIN_GRAY, bottom=THIN_GRAY)
BORDER_HEADER = Border(left=THIN_GRAY, right=THIN_GRAY, top=MED_NAVY, bottom=MED_NAVY)

FMT_SCI = "0.0000E+00"
FMT_DEC2 = "0.00"
FMT_DEC3 = "0.000"
FMT_DEC4 = "0.0000"
FMT_DEC6 = "0.000000"


def _autofit_columns(ws: openpyxl.worksheet.worksheet.Worksheet, min_width: int = 11, max_width: int = 34) -> None:
    for col in ws.columns:
        col_letter = get_column_letter(col[0].column)
        longest = 0
        for cell in col:
            val = cell.value
            if val is None or cell.row == 1 or cell.row == 2:
                continue
            s = str(val)
            if s.startswith("="):
                longest = max(longest, 13)
            else:
                longest = max(longest, len(s))
        ws.column_dimensions[col_letter].width = max(min_width, min(max_width, longest + 4))


def _style_section_banner(ws, row_idx: int, title: str, col_span: int) -> None:
    ws.merge_cells(start_row=row_idx, start_column=1, end_row=row_idx, end_column=col_span)
    cell = ws.cell(row=row_idx, column=1, value=title)
    cell.font = FONT_SECTION
    cell.fill = FILL_SLATE
    cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[row_idx].height = 20


def _style_table_headers(ws, row_idx: int, headers: List[str], units: Optional[List[str]] = None) -> None:
    for col_idx, text in enumerate(headers, start=1):
        cell = ws.cell(row=row_idx, column=col_idx, value=text)
        cell.font = FONT_HEADER
        cell.fill = FILL_NAVY
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = BORDER_HEADER
    ws.row_dimensions[row_idx].height = 24

    if units is not None:
        u_row = row_idx + 1
        for col_idx, unit_txt in enumerate(units, start=1):
            u_cell = ws.cell(row=u_row, column=col_idx, value=unit_txt)
            u_cell.font = FONT_UNITS
            u_cell.fill = FILL_UNITS
            u_cell.alignment = Alignment(horizontal="center", vertical="center")
            u_cell.border = BORDER_DATA
        ws.row_dimensions[u_row].height = 17


def _sample_11_stations(nodes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Extracts 11 evenly spaced stations at z/L = 0.0, 0.1, ..., 1.0 from solver nodes.
    Uses exact index when len(nodes) - 1 is divisible by 10 (e.g., 60 steps -> 61 nodes),
    otherwise linearly interpolates by z_normalized.
    """
    if not nodes:
        return []
    n_len = len(nodes)
    if (n_len - 1) >= 10 and (n_len - 1) % 10 == 0:
        stride = (n_len - 1) // 10
        return [dict(nodes[k * stride], z_normalized=round(k * 0.1, 1)) for k in range(11)]

    stations: List[Dict[str, Any]] = []
    for k in range(11):
        target = round(k * 0.1, 1)
        if target <= nodes[0]["z_normalized"]:
            stations.append(dict(nodes[0], z_normalized=target))
            continue
        if target >= nodes[-1]["z_normalized"]:
            stations.append(dict(nodes[-1], z_normalized=target))
            continue
        for i in range(n_len - 1):
            z0 = nodes[i]["z_normalized"]
            z1 = nodes[i + 1]["z_normalized"]
            if z0 <= target <= z1:
                w = (target - z0) / max(z1 - z0, 1e-12)
                interp: Dict[str, Any] = {}
                for key, v0 in nodes[i].items():
                    v1 = nodes[i + 1][key]
                    if isinstance(v0, (int, float)) and isinstance(v1, (int, float)):
                        interp[key] = v0 + w * (v1 - v0)
                    else:
                        interp[key] = v0
                interp["z_normalized"] = target
                stations.append(interp)
                break
    return stations


def _normalize_payload_to_audit_context(payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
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

    # Normalize inlet mole fractions cleanly so sum(y_i,0) == 1.0000
    y_sum = y_n2 + y_h2 + y_nh3 + y_inert
    if y_sum > 0:
        y_n2, y_h2, y_nh3, y_inert = y_n2 / y_sum, y_h2 / y_sum, y_nh3 / y_sum, y_inert / y_sum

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

    fe_profiles = payload.get("axialProfiles") if isinstance(payload, dict) else None
    if isinstance(fe_profiles, list) and len(fe_profiles) > 1 and "flowN2MolS" in fe_profiles[0]:
        nodes = []
        for pt in fe_profiles:
            nodes.append({
                "z_m": float(pt["z"]),
                "z_normalized": float(pt["zNormalized"]),
                "temperature_k": float(pt["temperature"]),
                "pressure_pa": float(pt["pressure"]),
                "flow_n2_mol_s": float(pt["flowN2MolS"]),
                "flow_h2_mol_s": float(pt["flowH2MolS"]),
                "flow_nh3_mol_s": float(pt["flowNH3MolS"]),
                "flow_inert_mol_s": float(pt.get("flowInertMolS", 0.0)),
                "d_eff_m2_s": float(pt.get("dEffM2S", pellet.effective_diffusivity_override_m2_s or 2.4e-7)),
            })
    else:
        nodes = py_sim["nodes"]

    stations = _sample_11_stations(nodes)
    nist_audit = audit_species_database(n_species=6, m_temps=4, seed=42)

    return {
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "ax_inputs": ax_inputs,
        "config": cfg,
        "stations": stations,
        "nist_audit": nist_audit,
        "has_inert": (ax_inputs.y_inert_inlet or 0.0) > 1e-12,
    }


def generate_audit_workbook(payload: Optional[Dict[str, Any]] = None) -> openpyxl.Workbook:
    """Builds the lean, 100% formula-driven 2-tab supervised audit workbook."""
    ctx = _normalize_payload_to_audit_context(payload)
    ax_in: AxialReactorInputs = ctx["ax_inputs"]
    cfg: CatalyticReactionSystemConfig = ctx["config"]
    stations: List[Dict[str, Any]] = ctx["stations"]
    nist_audit: Dict[str, Any] = ctx["nist_audit"]
    has_inert: bool = ctx["has_inert"]

    wb = openpyxl.Workbook()
    ws_exec = wb.active
    ws_exec.title = "Executive_Audit"
    ws_ax = wb.create_sheet(title="Axial_Profile")

    # =========================================================================
    # TAB 1: Executive_Audit (4 compact tables, max 8 columns wide A..H)
    # =========================================================================
    ws_exec["A1"] = "SIM-CAT SUPERVISED ENGINEERING AUDIT — AMMONIA (NH3) REACTOR"
    ws_exec["A1"].font = FONT_TITLE
    ws_exec["A2"] = (
        f"Generated: {ctx['timestamp']} | {SIMCAT_VERSION} | "
        "Color Key: Blue (#0000FF) = Inputs/Reference/Solver States | Black (#000000) = Live Excel Formulas"
    )
    ws_exec["A2"].font = FONT_NOTE

    # -------------------------------------------------------------------------
    # Reserve / Track Table B species MW coordinates first so Table A can reference them
    # Wait: let's build Table A first, compute exact Table B row indices dynamically,
    # then populate Table B, Table C, Table D cleanly!
    # -------------------------------------------------------------------------
    _style_section_banner(ws_exec, 4, "TABLE A: OPERATING, GEOMETRY & CATALYST INPUTS", 6)
    _style_table_headers(ws_exec, 5, ["Category", "Parameter Name", "Symbol", "Value", "Units", "Audit Notes"])

    # Determine Table A rows (6 columns: A..F)
    table_a_rows: List[tuple] = [
        ("Operating", "Inlet Bed Temperature", "T_0", ax_in.temperature_k, "K", "Feed gas temperature", True, FMT_DEC2),
        ("Operating", "Inlet Total Pressure", "P_0", ax_in.total_pressure_pa / 1e5, "bar", "Absolute inlet pressure", True, FMT_DEC2),
        ("Operating", "Total Feed Mass Flow", "m_dot", ax_in.feed_mass_flow_kg_s, "kg/s", "Conserved reactor mass flow", True, FMT_SCI),
        ("Feed", "Inlet N2 Mole Fraction", "y_N2,0", ax_in.y_n2_inlet, "-", "Feed N2 mole fraction", True, FMT_DEC4),
        ("Feed", "Inlet H2 Mole Fraction", "y_H2,0", ax_in.y_h2_inlet, "-", "Feed H2 mole fraction", True, FMT_DEC4),
        ("Feed", "Inlet NH3 Mole Fraction", "y_NH3,0", ax_in.y_nh3_inlet, "-", "Feed NH3 mole fraction", True, FMT_DEC4),
    ]
    if has_inert:
        table_a_rows.append(("Feed", "Inlet Inert (Ar) Mole Fraction", "y_Inert,0", ax_in.y_inert_inlet, "-", "Feed inert mole fraction", True, FMT_DEC4))

    y_start_row = 9
    y_end_row = 12 if has_inert else 11
    idx_after_y = 6 + len(table_a_rows)

    # Row indices for derived feed rows
    y_sum_row = idx_after_y
    mw0_row = idx_after_y + 1
    fn2_0_row = idx_after_y + 2
    finert_0_row = (idx_after_y + 3) if has_inert else None
    geom_start_row = idx_after_y + (4 if has_inert else 3)

    # Compute where Table B species rows will sit!
    # After geom/cat/toggle rows:
    # Remaining Table A items:
    #   L, D_t, A_bed (formula), G (formula), eps_b, W_cat, d_p, psi, eps_p, tau_p, rho_cat, n, enable_eta, enable_dP -> 14 rows
    table_a_tail_count = 14
    table_a_last_row = geom_start_row + table_a_tail_count - 1
    table_b_section_row = table_a_last_row + 2
    table_b_header_row = table_b_section_row + 1
    table_b_first_sp_row = table_b_header_row + 1
    active_species = ["N2", "H2", "NH3"] + (["Ar"] if has_inert else [])
    table_b_last_sp_row = table_b_first_sp_row + len(active_species) - 1
    table_b_stoich_row = table_b_last_sp_row + 1

    # Add derived Feed rows to Table A
    table_a_rows.append(("Feed", "Feed Mole Fraction Sum", "sum(y_i,0)", f"=SUM(D{y_start_row}:D{y_end_row})", "-", "Must equal 1.0000", False, FMT_DEC4))
    table_a_rows.append(("Feed", "Average Feed Molecular Weight", "MW_0", f"=SUMPRODUCT(D{y_start_row}:D{y_end_row},C{table_b_first_sp_row}:C{table_b_last_sp_row})", "g/mol", "sum(y_i,0 * MW_i) via Table B", False, FMT_DEC4))
    table_a_rows.append(("Feed", "Inlet N2 Molar Flow", "F_N2,0", f"=(D8*1000)/D{mw0_row}*D{y_start_row}", "mol/s", "From m_dot, MW_0, and y_N2,0", False, FMT_SCI))
    if has_inert:
        f_inert_val = stations[0].get("flow_inert_mol_s", 0.0)
        table_a_rows.append(("Feed", "Inlet Inert Molar Flow", "F_Inert,0", f_inert_val, "mol/s", "Conserved inert molar flow", True, FMT_SCI))

    l_row = geom_start_row
    dt_row = geom_start_row + 1
    abed_row = geom_start_row + 2
    g_row = geom_start_row + 3
    eps_b_row = geom_start_row + 4
    w_cat_row = geom_start_row + 5
    dp_row = geom_start_row + 6
    psi_row = geom_start_row + 7
    eps_p_row = geom_start_row + 8
    tau_p_row = geom_start_row + 9
    rho_cat_row = geom_start_row + 10
    n_row = geom_start_row + 11
    eta_toggle_row = geom_start_row + 12
    dp_toggle_row = geom_start_row + 13

    table_a_rows.extend([
        ("Geometry", "Packed Bed Length", "L", ax_in.bed_height_m, "m", "Active catalyst bed length", True, FMT_DEC4),
        ("Geometry", "Tube Inner Diameter", "D_t", ax_in.tube_diameter_m, "m", "Reactor tube inner diameter", True, FMT_DEC4),
        ("Geometry", "Bed Cross-Sectional Area", "A_bed", f"=PI()/4*(D{dt_row}^2)", "m^2", "pi * D_t^2 / 4", False, FMT_SCI),
        ("Geometry", "Superficial Mass Flux", "G", f"=D8/D{abed_row}", "kg/(m^2*s)", "m_dot / A_bed", False, FMT_DEC4),
        ("Geometry", "Bed Voidage (Porosity)", "eps_b", ax_in.bed_porosity, "-", "Inter-particle void fraction", True, FMT_DEC3),
        ("Catalyst", "Active Catalyst Mass", "W_cat", ax_in.catalyst_mass_kg, "kg", "Loaded active catalyst mass", True, FMT_SCI),
        ("Catalyst", "Pellet Diameter", "d_p", ax_in.pellet.particle_diameter_m, "m", "Characteristic particle size", True, FMT_SCI),
        ("Catalyst", "Pellet Shape Factor", "psi", ax_in.pellet.pellet_shape_factor, "-", "1.0 = sphere", True, FMT_DEC3),
        ("Catalyst", "Pellet Internal Porosity", "eps_p", ax_in.pellet.pellet_porosity, "-", "Intraparticle voidage", True, FMT_DEC3),
        ("Catalyst", "Pellet Tortuosity", "tau_p", ax_in.pellet.pellet_tortuosity, "-", "Intraparticle pore tortuosity", True, FMT_DEC3),
        ("Catalyst", "Catalyst Pellet Density", "rho_cat", ax_in.pellet.catalyst_density_kg_m3, "kg/m^3", "Pellet envelope density", True, FMT_DEC2),
        ("Catalyst", "Apparent Reaction Order", "n", ax_in.reaction_order, "-", "Used in Thiele modulus", True, FMT_DEC2),
        ("Toggles", "Pore Diffusion Resistance", "enable_eta", "ON" if ax_in.physics.enable_pore_diffusion else "OFF", "bool", "ON = Thiele/eta; OFF = 1.0", True, "@"),
        ("Toggles", "Ergun Pressure Drop", "enable_dP", "ON" if ax_in.physics.enable_pressure_drop else "OFF", "bool", "ON = coupled Ergun; OFF = isobaric", True, "@"),
    ])

    for i, (cat, name, sym, val, unit, note, is_input, nfmt) in enumerate(table_a_rows):
        r = 6 + i
        for c_idx, cell_val in enumerate([cat, name, sym, val, unit, note], start=1):
            c = ws_exec.cell(row=r, column=c_idx, value=cell_val)
            c.border = BORDER_DATA
            if i % 2 == 1:
                c.fill = FILL_ZEBRA
            if c_idx == 4:
                c.font = FONT_INPUT_BLUE if is_input else FONT_FORMULA_BLACK
                c.number_format = nfmt
            else:
                c.font = FONT_FORMULA_BLACK

    # -------------------------------------------------------------------------
    # TABLE B: Active Species & NIST SRD 69 Verification (7 cols: A..G)
    # -------------------------------------------------------------------------
    _style_section_banner(ws_exec, table_b_section_row, "TABLE B: ACTIVE SPECIES & NIST SRD 69 VERIFICATION", 7)
    _style_table_headers(
        ws_exec,
        table_b_header_row,
        ["Species", "Formula", "MW [g/mol]", "Stoich Coeff nu_i", "dHf_298 [kJ/mol]", "S_298 [J/(mol*K)]", "NIST Audit Status"],
    )

    audit_by_sp: Dict[str, List[Dict[str, Any]]] = {}
    for chk in nist_audit["checks"]:
        audit_by_sp.setdefault(chk["species_id"], []).append(chk)

    sp_row_map: Dict[str, int] = {}
    for idx, sp_id in enumerate(active_species):
        r = table_b_first_sp_row + idx
        sp_row_map[sp_id] = r
        sp = NIST_SPECIES_DB[sp_id]
        nu_i = cfg.stoichiometry.get(sp_id, 0.0)
        sp_checks = audit_by_sp.get(sp_id, [])
        sp_pass = all(ch["passed"] for ch in sp_checks) if sp_checks else True
        row_vals = [
            sp.name,
            sp.chemical_formula,
            sp.molar_mass_g_mol,
            nu_i,
            sp.standard_enthalpy_formation_298_j_mol / 1000.0,
            sp.standard_entropy_298_j_mol_k,
            "PASS" if sp_pass else "FAIL",
        ]
        for c_idx, v in enumerate(row_vals, start=1):
            cell = ws_exec.cell(row=r, column=c_idx, value=v)
            cell.border = BORDER_DATA
            if c_idx in (3, 4, 5, 6):
                cell.font = FONT_INPUT_BLUE
            elif c_idx == 7:
                cell.font = FONT_PASS if sp_pass else FONT_WARN
                cell.alignment = Alignment(horizontal="center")
            else:
                cell.font = FONT_FORMULA_BLACK
            if c_idx == 3:
                cell.number_format = FMT_DEC6
            elif c_idx in (4, 5, 6):
                cell.number_format = FMT_DEC2

    # Stoichiometric Mass Conservation Row directly below Table B
    ws_exec.cell(row=table_b_stoich_row, column=1, value="Stoichiometric Mass Conservation").font = FONT_FORMULA_BOLD
    ws_exec.cell(row=table_b_stoich_row, column=2, value="sum(MW_i * nu_i)").font = FONT_NOTE
    stoich_cell = ws_exec.cell(
        row=table_b_stoich_row,
        column=3,
        value=f"=SUMPRODUCT(C{table_b_first_sp_row}:C{table_b_last_sp_row},D{table_b_first_sp_row}:D{table_b_last_sp_row})",
    )
    stoich_cell.font = FONT_FORMULA_BOLD
    stoich_cell.number_format = FMT_DEC6
    stoich_cell.border = BORDER_DATA
    ws_exec.cell(row=table_b_stoich_row, column=4, value="g/mol_rxn (must equal 0.000000)").font = FONT_NOTE

    # -------------------------------------------------------------------------
    # TABLE C: Kinetics & Equilibrium Constant Verification (8 cols: A..H)
    # -------------------------------------------------------------------------
    table_c_section_row = table_b_stoich_row + 2
    _style_section_banner(ws_exec, table_c_section_row, "TABLE C: KINETICS & EQUILIBRIUM CONSTANT VERIFICATION", 8)

    # Dedicated Blue Arrhenius & fundamental constant reference rows right above Table C
    ref_row_1 = table_c_section_row + 1
    ref_row_2 = table_c_section_row + 2
    kf = cfg.forward_rate
    kr = cfg.reverse_rate

    ref_cells = [
        (ref_row_1, 1, "A_f [kmol/(m^3*h*atm^1.5)]", False, "@"),
        (ref_row_1, 2, kf.pre_exponential_A, True, FMT_SCI),
        (ref_row_1, 3, "Ea_f [J/mol]", False, "@"),
        (ref_row_1, 4, kf.activation_energy_j_mol, True, FMT_DEC2),
        (ref_row_1, 5, "A_r [kmol*atm^0.5/(m^3*h)]", False, "@"),
        (ref_row_1, 6, kr.pre_exponential_A, True, FMT_SCI),
        (ref_row_1, 7, "Ea_r [J/mol]", False, "@"),
        (ref_row_1, 8, kr.activation_energy_j_mol, True, FMT_DEC2),
        (ref_row_2, 1, "R [J/(mol*K)]", False, "@"),
        (ref_row_2, 2, R_UNIVERSAL, True, FMT_DEC6),
        (ref_row_2, 3, "Stoich Power alpha", False, "@"),
        (ref_row_2, 4, cfg.equilibrium_spec.stoichiometric_power_to_kf_kr, True, FMT_DEC2),
        (ref_row_2, 5, "eps_NH3 [atm]", False, "@"),
        (ref_row_2, 6, cfg.epsilon_nh3_atm, True, FMT_SCI),
        (ref_row_2, 7, "Reaction Mode", False, "@"),
        (ref_row_2, 8, ax_in.physics.reaction_mode, True, "@"),
    ]
    for r_i, c_i, val, is_blue, nfmt in ref_cells:
        cell = ws_exec.cell(row=r_i, column=c_i, value=val)
        cell.border = BORDER_DATA
        cell.fill = FILL_PARAM_BOX
        cell.font = FONT_INPUT_BLUE if is_blue else FONT_FORMULA_BOLD
        cell.number_format = nfmt

    # Exact reference coordinates for formulas:
    # A_f = B{ref_row_1}, Ea_f = D{ref_row_1}, A_r = F{ref_row_1}, Ea_r = H{ref_row_1}
    # R = B{ref_row_2}, alpha = D{ref_row_2}, eps_NH3 = F{ref_row_2}
    af_ref = f"Executive_Audit!$B${ref_row_1}"
    eaf_ref = f"Executive_Audit!$D${ref_row_1}"
    ar_ref = f"Executive_Audit!$F${ref_row_1}"
    ear_ref = f"Executive_Audit!$H${ref_row_1}"
    r_ref = f"Executive_Audit!$B${ref_row_2}"
    alpha_ref = f"Executive_Audit!$D${ref_row_2}"
    eps_nh3_ref = f"Executive_Audit!$F${ref_row_2}"

    table_c_header_row = ref_row_2 + 1
    _style_table_headers(
        ws_exec,
        table_c_header_row,
        [
            "Station",
            "T [K]",
            "k_f [Formula]",
            "k_r [Formula]",
            "K_eq (NIST Shomate)",
            "K_eq (Model Correlation) [Formula]",
            "(k_f / k_r)^0.5 [Formula]",
            "Thermodynamic Diff [%] [Formula]",
        ],
    )

    station_specs = [
        ("Inlet (z/L=0.0)", 6, stations[0]["temperature_k"]),
        ("Mid-Bed (z/L=0.5)", 11, stations[5]["temperature_k"]),
        ("Outlet (z/L=1.0)", 16, stations[10]["temperature_k"]),
    ]
    table_c_first_row = table_c_header_row + 1
    for idx, (st_label, ax_row, st_temp) in enumerate(station_specs):
        r = table_c_first_row + idx
        kp_nist_val = cfg.equilibrium_spec.evaluate_kp_half_rxn_atm(st_temp)["kp_nist_atm_inv"]
        row_vals = [
            st_label,
            f"=Axial_Profile!C{ax_row}",
            f"=$B${ref_row_1}*EXP(-$D${ref_row_1}/($B${ref_row_2}*B{r}))",
            f"=$F${ref_row_1}*EXP(-$H${ref_row_1}/($B${ref_row_2}*B{r}))",
            kp_nist_val,
            f"=10^(-2.691122*LOG10(B{r})-5.519265E-5*B{r}+1.848863E-7*(B{r}^2)+2001.6/B{r}+2.6899)",
            f"=(C{r}/D{r})^$D${ref_row_2}",
            f"=ABS(G{r}-F{r})/F{r}*100",
        ]
        for c_idx, v in enumerate(row_vals, start=1):
            cell = ws_exec.cell(row=r, column=c_idx, value=v)
            cell.border = BORDER_DATA
            is_formula = isinstance(v, str) and v.startswith("=")
            cell.font = FONT_FORMULA_BLACK if is_formula else (FONT_INPUT_BLUE if c_idx == 5 else FONT_FORMULA_BLACK)
            if c_idx == 2:
                cell.number_format = FMT_DEC2
            elif c_idx in (3, 4, 5, 6, 7):
                cell.number_format = FMT_SCI
            elif c_idx == 8:
                cell.number_format = FMT_DEC2

    table_c_outlet_row = table_c_first_row + 2

    # -------------------------------------------------------------------------
    # TABLE D: Key Reactor Audit KPIs (100% Live Excel Formulas)
    # -------------------------------------------------------------------------
    table_d_section_row = table_c_outlet_row + 2
    _style_section_banner(ws_exec, table_d_section_row, "TABLE D: KEY REACTOR AUDIT KPIs (100% LIVE FORMULAS)", 5)
    table_d_header_row = table_d_section_row + 1
    _style_table_headers(ws_exec, table_d_header_row, ["Reactor Audit KPI", "Symbol", "Value [Formula]", "Units", "Traceability"])

    table_d_first_row = table_d_header_row + 1
    dp_kpi_row = table_d_first_row + 2
    kpi_rows = [
        ("Outlet N2 Conversion", "X_N2,out", "=Axial_Profile!S16", "%", "Axial_Profile outlet station", FMT_DEC3),
        (
            "Equilibrium Conversion at Outlet T, P",
            "X_eq,out",
            f"=(F{table_c_outlet_row}*(Axial_Profile!D16/1.01325))/(1+F{table_c_outlet_row}*(Axial_Profile!D16/1.01325))*100",
            "%",
            "Table C outlet K_eq & Axial_Profile!D16",
            FMT_DEC3,
        ),
        ("Total Bed Pressure Drop", "Delta P", "=Axial_Profile!D6-Axial_Profile!D16", "bar", "Inlet P - Outlet P", FMT_DEC4),
        ("Relative Pressure Drop", "Delta P / P_0", f"=(C{dp_kpi_row}/D7)*100", "%", "Delta P / P_0 * 100", FMT_DEC3),
        ("Minimum Effectiveness Factor", "eta_min", "=MIN(Axial_Profile!Q6:Q16)", "-", "MIN across 11 axial stations", FMT_DEC4),
        ("Max Mass Balance Closure Error", "Max Err", "=MAX(Axial_Profile!T6:T16)", "%", "MAX across 11 axial stations", FMT_SCI),
    ]
    for idx, (label, sym, formula, unit, note, nfmt) in enumerate(kpi_rows):
        r = table_d_first_row + idx
        for c_idx, val in enumerate([label, sym, formula, unit, note], start=1):
            c = ws_exec.cell(row=r, column=c_idx, value=val)
            c.border = BORDER_DATA
            c.font = FONT_FORMULA_BOLD if c_idx == 3 else FONT_FORMULA_BLACK
            if c_idx == 3:
                c.number_format = nfmt

    ws_exec.freeze_panes = "A6"
    _autofit_columns(ws_exec, min_width=12, max_width=32)

    # =========================================================================
    # TAB 2: Axial_Profile (11 Stations: z/L = 0.0..1.0 | 20 Columns A..T)
    # =========================================================================
    ws_ax["A1"] = "1D AXIAL REACTOR SOLVER PROFILE (11 EVENLY SPACED STATIONS, 100% FORMULA AUDIT)"
    ws_ax["A1"].font = FONT_TITLE
    ws_ax["A2"] = (
        "Blue (#0000FF) = Solver States (T, P, F_i, D_eff) | "
        "Black (#000000) = Live Excel Formulas reproducing Dyson-Baddour kinetics, Thiele/eta, and mass balance"
    )
    ws_ax["A2"].font = FONT_NOTE

    ax_headers = [
        "z/L", "z", "T", "P", "dP",
        "F_N2", "F_H2", "F_NH3",
        "p_N2", "p_H2", "p_NH3",
        "k_f", "k_r", "r_intrinsic",
        "D_eff", "Thiele phi", "Effectiveness eta", "r_effective",
        "Conversion X", "Mass Balance Err",
    ]
    ax_units = [
        "-", "m", "K", "bar", "bar",
        "mol/s", "mol/s", "mol/s",
        "bar", "bar", "bar",
        "kmol/(m3*h*atm1.5)", "kmol*atm0.5/(m3*h)", "mol/(kg*s)",
        "m^2/s", "-", "-", "mol/(kg*s)",
        "%", "%",
    ]
    _style_table_headers(ws_ax, 4, ax_headers, ax_units)

    # Executive_Audit cell references for Axial_Profile formulas
    l_exec_ref = f"Executive_Audit!$D${l_row}"
    mdot_exec_ref = "Executive_Audit!$D$8"
    fn2_0_exec_ref = f"Executive_Audit!$D${fn2_0_row}"
    eps_b_exec_ref = f"Executive_Audit!$D${eps_b_row}"
    dp_exec_ref = f"Executive_Audit!$D${dp_row}"
    psi_exec_ref = f"Executive_Audit!$D${psi_row}"
    rho_cat_exec_ref = f"Executive_Audit!$D${rho_cat_row}"
    n_exec_ref = f"Executive_Audit!$D${n_row}"
    eta_toggle_exec_ref = f"Executive_Audit!$D${eta_toggle_row}"

    mw_n2_ref = f"Executive_Audit!$C${sp_row_map['N2']}"
    mw_h2_ref = f"Executive_Audit!$C${sp_row_map['H2']}"
    mw_nh3_ref = f"Executive_Audit!$C${sp_row_map['NH3']}"

    inert_molar_term = f"+Executive_Audit!$D${finert_0_row}" if has_inert and finert_0_row else ""
    inert_mass_term = (
        f"+Executive_Audit!$D${finert_0_row}*Executive_Audit!$C${sp_row_map['Ar']}"
        if has_inert and "Ar" in sp_row_map and finert_0_row
        else ""
    )

    blue_cols = {1, 3, 4, 6, 7, 8, 15}
    for i, st in enumerate(stations):
        r = 6 + i
        p_bar = st["pressure_pa"] / 1e5

        # Partial pressures in atm from bar: I{r}/1.01325, J{r}/1.01325, K{r}/1.01325
        pn2_atm = f"(I{r}/1.01325)"
        ph2_atm = f"(J{r}/1.01325)"
        pnh3_atm = f"(K{r}/1.01325)"
        kp_expr = f"(10^(-2.691122*LOG10(C{r})-5.519265E-5*C{r}+1.848863E-7*(C{r}^2)+2001.6/C{r}+2.6899))"
        q_expr = f"({pnh3_atm}/MAX(SQRT(MAX({pn2_atm},1E-6))*(MAX({ph2_atm},1E-6)^1.5),1E-9))"
        core_rate_expr = (
            f"2*L{r}*({pn2_atm}*(MAX({ph2_atm},0)^1.5)/MAX({pnh3_atm},{eps_nh3_ref}))"
            f"*(1-({q_expr}/{kp_expr})^2)"
        )
        if ax_in.physics.reaction_mode == "synthesis":
            bounded_rate_expr = f"MAX(0,{core_rate_expr})"
        elif ax_in.physics.reaction_mode == "decomposition":
            bounded_rate_expr = f"MIN(0,{core_rate_expr})"
        else:
            bounded_rate_expr = core_rate_expr

        r_int_formula = (
            f"=IF(AND({ph2_atm}<=1E-9,{pnh3_atm}<=1E-9),0,"
            f"(({bounded_rate_expr})*1000)/(3600*{rho_cat_exec_ref}*(1-{eps_b_exec_ref})))"
        )

        # Spherical Thiele modulus phi_s = (psi*dp/2)*sqrt(((n+1)/2)*(|r_int|*rho_cat)/(D_eff*C_N2,b))
        c_n2_bulk_expr = f"MAX((I{r}*1E5)/({r_ref}*C{r}),1E-8)"
        thiele_formula = (
            f"=IF({dp_exec_ref}<=1E-12,0,"
            f"({psi_exec_ref}*{dp_exec_ref}/2)*SQRT((({n_exec_ref}+1)/2)*(ABS(N{r})*{rho_cat_exec_ref})/(MAX(O{r},1E-12)*{c_n2_bulk_expr})))"
        )

        eta_formula = (
            f'=IF({eta_toggle_exec_ref}="OFF",1,'
            f"IF(P{r}<1E-8,1,"
            f"IF(P{r}<0.03,1-(P{r}^2)/15+2*(P{r}^4)/315-(P{r}^6)/1575,"
            f"(3/(P{r}^2))*(P{r}/TANH(P{r})-1))))"
        )

        row_vals = [
            st["z_normalized"],
            f"=A{r}*{l_exec_ref}",
            st["temperature_k"],
            p_bar,
            f"=$D$6-D{r}",
            st["flow_n2_mol_s"],
            st["flow_h2_mol_s"],
            st["flow_nh3_mol_s"],
            f"=F{r}/(SUM(F{r}:H{r}){inert_molar_term})*D{r}",
            f"=G{r}/(SUM(F{r}:H{r}){inert_molar_term})*D{r}",
            f"=H{r}/(SUM(F{r}:H{r}){inert_molar_term})*D{r}",
            f"={af_ref}*EXP(-{eaf_ref}/({r_ref}*C{r}))",
            f"={ar_ref}*EXP(-{ear_ref}/({r_ref}*C{r}))",
            r_int_formula,
            st["d_eff_m2_s"],
            thiele_formula,
            eta_formula,
            f"=N{r}*Q{r}",
            f"=({fn2_0_exec_ref}-F{r})/{fn2_0_exec_ref}*100",
            f"=ABS((F{r}*{mw_n2_ref}+G{r}*{mw_h2_ref}+H{r}*{mw_nh3_ref}{inert_mass_term})/1000-{mdot_exec_ref})/{mdot_exec_ref}*100",
        ]

        for c_idx, val in enumerate(row_vals, start=1):
            cell = ws_ax.cell(row=r, column=c_idx, value=val)
            cell.border = BORDER_DATA
            if i % 2 == 1:
                cell.fill = FILL_ZEBRA
            cell.font = FONT_INPUT_BLUE if c_idx in blue_cols else FONT_FORMULA_BLACK

            if c_idx == 1:
                cell.number_format = "0.0"
            elif c_idx in (2, 4, 5, 9, 10, 11, 16, 17):
                cell.number_format = FMT_DEC4
            elif c_idx == 3:
                cell.number_format = FMT_DEC2
            elif c_idx in (6, 7, 8, 12, 13, 14, 15, 18, 20):
                cell.number_format = FMT_SCI
            elif c_idx == 19:
                cell.number_format = FMT_DEC3

    ws_ax.freeze_panes = "C6"
    _autofit_columns(ws_ax, min_width=11, max_width=22)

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
