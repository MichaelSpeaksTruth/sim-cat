"""
Lean, Data-Only 2-Tab Formula-Driven Audit Workbook (.xlsx) Generator for Sim-Cat.

Generates a compact, print-ready Excel workbook (`SimCat_NH3_Audit_<YYYYMMDD_HHMM>.xlsx`)
with strictly two tabs:
  1. Executive_Audit: 3 data-only tables (Inputs, Active Species & NIST Constants,
     Kinetics/Equilibrium Check & Reactor Summary KPIs).
  2. Axial_Profile: 11 evenly spaced stations (z/L = 0.0..1.0) across 18 core columns
     (plus D_eff column only if spatially varying), with live Excel formulas on all
     derived cells and zero subtitle/legend/filler prose.
"""

from __future__ import annotations

import io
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
from species_registry import NIST_SPECIES_DB, R_UNIVERSAL

# Clean Neutral Styling (Standard black text, neutral dark headers, subtle zebra, thin grid)
FONT_TITLE = Font(name="Calibri", size=12, bold=True, color="000000")
FONT_SECTION = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
FONT_HEADER = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
FONT_UNITS = Font(name="Calibri", size=9, italic=True, color="334155")
FONT_BODY = Font(name="Calibri", size=10, bold=False, color="000000")
FONT_BOLD = Font(name="Calibri", size=10, bold=True, color="000000")

FILL_DARK = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
FILL_SUB = PatternFill(start_color="334155", end_color="334155", fill_type="solid")
FILL_UNITS = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")
FILL_ZEBRA = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")
FILL_CONST = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")

THIN_GRAY = Side(border_style="thin", color="CBD5E1")
MED_DARK = Side(border_style="medium", color="1E293B")
BORDER_DATA = Border(left=THIN_GRAY, right=THIN_GRAY, top=THIN_GRAY, bottom=THIN_GRAY)
BORDER_HEADER = Border(left=THIN_GRAY, right=THIN_GRAY, top=MED_DARK, bottom=MED_DARK)

FMT_SCI = "0.0000E+00"
FMT_DEC2 = "0.00"
FMT_DEC3 = "0.000"
FMT_DEC4 = "0.0000"
FMT_DEC6 = "0.000000"


def _configure_landscape_fit(ws: openpyxl.worksheet.worksheet.Worksheet) -> None:
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
    ws.page_setup.paperSize = ws.PAPERSIZE_LETTER
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 1


def _autofit_columns(ws: openpyxl.worksheet.worksheet.Worksheet, min_width: int = 10, max_width: int = 30) -> None:
    for col in ws.columns:
        col_letter = get_column_letter(col[0].column)
        longest = 0
        for cell in col:
            val = cell.value
            if val is None or cell.row == 1:
                continue
            s = str(val)
            longest = max(longest, 12 if s.startswith("=") else len(s))
        ws.column_dimensions[col_letter].width = max(min_width, min(max_width, longest + 3))


def _style_section_banner(ws, row_idx: int, title: str, col_span: int) -> None:
    ws.merge_cells(start_row=row_idx, start_column=1, end_row=row_idx, end_column=col_span)
    cell = ws.cell(row=row_idx, column=1, value=title)
    cell.font = FONT_SECTION
    cell.fill = FILL_SUB
    cell.alignment = Alignment(horizontal="left", vertical="center", indent=1)
    ws.row_dimensions[row_idx].height = 19


def _style_table_headers(ws, row_idx: int, headers: List[str], units: Optional[List[str]] = None) -> None:
    for col_idx, text in enumerate(headers, start=1):
        cell = ws.cell(row=row_idx, column=col_idx, value=text)
        cell.font = FONT_HEADER
        cell.fill = FILL_DARK
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = BORDER_HEADER
    ws.row_dimensions[row_idx].height = 22

    if units is not None:
        u_row = row_idx + 1
        for col_idx, unit_txt in enumerate(units, start=1):
            u_cell = ws.cell(row=u_row, column=col_idx, value=unit_txt)
            u_cell.font = FONT_UNITS
            u_cell.fill = FILL_UNITS
            u_cell.alignment = Alignment(horizontal="center", vertical="center")
            u_cell.border = BORDER_DATA
        ws.row_dimensions[u_row].height = 16


def _solve_exact_nh3_equilibrium_conversion(
    kp_atm_inv: float,
    p_bar: float,
    y_n2_0: float,
    y_h2_0: float,
    y_nh3_0: float,
) -> float:
    """
    Solves exact stoichiometric equilibrium conversion X_eq (N2 basis) for:
        N2 + 3 H2 <=> 2 NH3   (equivalently 0.5 N2 + 1.5 H2 <=> NH3)
    where at equilibrium Q_p(X_eq) == K_p(T):
        Q_p(X) = y_NH3(X) / (y_N2(X)^0.5 * y_H2(X)^1.5 * P_atm)
    Uses bisection over the physical stoichiometric bounds [X_min, X_max].
    """
    import math

    p_atm = max(p_bar, 1e-6) / 1.01325
    y_n2 = max(y_n2_0, 1e-12)
    x_min = -(y_nh3_0 / (2.0 * y_n2)) * 0.999999 if y_nh3_0 > 0 else 0.0
    x_max = min(0.999999, (y_h2_0 / (3.0 * y_n2)) * 0.999999)
    if x_max <= x_min:
        return 0.0

    def f_residual(x: float) -> float:
        n_tot = 1.0 - 2.0 * y_n2 * x
        yn2 = (y_n2 * (1.0 - x)) / n_tot
        yh2 = (y_h2_0 - 3.0 * y_n2 * x) / n_tot
        ynh3 = (y_nh3_0 + 2.0 * y_n2 * x) / n_tot
        q_p = ynh3 / (math.sqrt(yn2) * (yh2 ** 1.5) * p_atm)
        return q_p - kp_atm_inv

    lo, hi = x_min, x_max
    if f_residual(lo) >= 0.0:
        return lo
    if f_residual(hi) <= 0.0:
        return hi

    for _ in range(100):
        mid = 0.5 * (lo + hi)
        if f_residual(mid) < 0.0:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _sample_11_stations(nodes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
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

    raw_deff = raw_inputs.get("effectiveDiffusivity", raw_inputs.get("effective_diffusivity_m2_s"))
    pellet = CatalystPelletSpec(
        particle_diameter_m=float(raw_inputs.get("particleDiameter", raw_inputs.get("particle_diameter_m", 0.00035))),
        pellet_shape_factor=shape_factor,
        pellet_porosity=float(raw_inputs.get("pelletPorosity", raw_inputs.get("pellet_porosity", 0.38))),
        pellet_tortuosity=float(raw_inputs.get("pelletTortuosity", raw_inputs.get("pellet_tortuosity", 3.3))),
        mean_pore_diameter_m=mean_pore,
        catalyst_density_kg_m3=float(raw_inputs.get("catalystDensity", raw_inputs.get("catalyst_density_kg_m3", 2750.0))),
        catalyst_thermal_cond_w_m_k=float(raw_inputs.get("catalystThermalCond", raw_inputs.get("catalyst_thermal_cond_w_m_k", 1.35))),
        diffusivity_mode="BOSANQUET_AUTO" if diff_mode == "BOSANQUET_AUTO" else "USER_SUPPLIED",
        effective_diffusivity_override_m2_s=float(raw_deff) if raw_deff is not None else 2.4e-7,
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
    d_eff_vals = [float(s["d_eff_m2_s"]) for s in stations]
    d_eff_varies = (max(d_eff_vals) - min(d_eff_vals)) > 1e-12 if d_eff_vals else False

    return {
        "ax_inputs": ax_inputs,
        "config": cfg,
        "stations": stations,
        "has_inert": (ax_inputs.y_inert_inlet or 0.0) > 1e-12,
        "d_eff_varies": d_eff_varies,
    }


def generate_audit_workbook(payload: Optional[Dict[str, Any]] = None) -> openpyxl.Workbook:
    """Builds the lean, data-only 2-tab formula-driven supervised audit workbook."""
    ctx = _normalize_payload_to_audit_context(payload)
    ax_in: AxialReactorInputs = ctx["ax_inputs"]
    cfg: CatalyticReactionSystemConfig = ctx["config"]
    stations: List[Dict[str, Any]] = ctx["stations"]
    has_inert: bool = ctx["has_inert"]
    d_eff_varies: bool = ctx["d_eff_varies"]

    wb = openpyxl.Workbook()
    ws_exec = wb.active
    ws_exec.title = "Executive_Audit"
    ws_ax = wb.create_sheet(title="Axial_Profile")

    # =========================================================================
    # TAB 1: Executive_Audit (3 tight data-only tables, no subtitles/legends)
    # =========================================================================
    ws_exec["A1"] = "SIM-CAT — AMMONIA (NH3) REACTOR AUDIT"
    ws_exec["A1"].font = FONT_TITLE

    # -------------------------------------------------------------------------
    # TABLE 1 — Reactor & Catalyst Inputs (Columns: Parameter | Value | Units)
    # -------------------------------------------------------------------------
    _style_section_banner(ws_exec, 3, "TABLE 1: REACTOR & CATALYST INPUTS", 3)
    _style_table_headers(ws_exec, 4, ["Parameter", "Value", "Units"])

    # Row indices starting at Row 5
    # 5: T0, 6: P0, 7: m_dot, 8: y_N2,0, 9: y_H2,0, 10: y_NH3,0, [11: y_Inert,0]
    t1_rows: List[tuple] = [
        ("Inlet Temperature T0", ax_in.temperature_k, "K", FMT_DEC2),
        ("Inlet Pressure P0", ax_in.total_pressure_pa / 1e5, "bar", FMT_DEC2),
        ("Mass Flow m_dot", ax_in.feed_mass_flow_kg_s, "kg/s", FMT_SCI),
        ("Feed Mole Fraction y_N2,0", ax_in.y_n2_inlet, "-", FMT_DEC4),
        ("Feed Mole Fraction y_H2,0", ax_in.y_h2_inlet, "-", FMT_DEC4),
        ("Feed Mole Fraction y_NH3,0", ax_in.y_nh3_inlet, "-", FMT_DEC4),
    ]
    if has_inert:
        t1_rows.append(("Feed Mole Fraction y_Inert,0", ax_in.y_inert_inlet, "-", FMT_DEC4))

    y_start_row = 8
    y_end_row = 11 if has_inert else 10
    cur_r = 5 + len(t1_rows)  # Feed Sum row

    t1_rows.append(("Feed Mole Fraction Sum", f"=SUM(B{y_start_row}:B{y_end_row})", "-", FMT_DEC4))
    cur_r += 1

    f_inert_row: Optional[int] = None
    if has_inert:
        f_inert_row = cur_r
        t1_rows.append(("Inert Molar Flow F_Inert,0", stations[0].get("flow_inert_mol_s", 0.0), "mol/s", FMT_SCI))
        cur_r += 1

    l_row = cur_r
    dt_row = cur_r + 1
    area_row = cur_r + 2
    flux_row = cur_r + 3
    eps_b_row = cur_r + 4
    w_cat_row = cur_r + 5
    dp_row = cur_r + 6
    eps_p_row = cur_r + 7
    tau_p_row = cur_r + 8
    rho_cat_row = cur_r + 9

    t1_rows.extend([
        ("Bed Length L", ax_in.bed_height_m, "m", FMT_DEC4),
        ("Tube ID Dt", ax_in.tube_diameter_m, "m", FMT_DEC4),
        ("Bed Area A", f"=PI()/4*(B{dt_row}^2)", "m^2", FMT_SCI),
        ("Mass Flux G", f"=B7/B{area_row}", "kg/(m^2*s)", FMT_DEC4),
        ("Bed Voidage eps_b", ax_in.bed_porosity, "-", FMT_DEC3),
        ("Catalyst Mass W_cat", ax_in.catalyst_mass_kg, "kg", FMT_SCI),
        ("Pellet Diameter dp", ax_in.pellet.particle_diameter_m, "m", FMT_SCI),
        ("Pellet Porosity eps_p", ax_in.pellet.pellet_porosity, "-", FMT_DEC3),
        ("Tortuosity tau_p", ax_in.pellet.pellet_tortuosity, "-", FMT_DEC3),
        ("Catalyst Density rho_cat", ax_in.pellet.catalyst_density_kg_m3, "kg/m^3", FMT_DEC2),
    ])

    # Include toggle rows ONLY if explicitly OFF
    eta_toggle_row: Optional[int] = None
    if not ax_in.physics.enable_pore_diffusion:
        eta_toggle_row = 5 + len(t1_rows)
        t1_rows.append(("Pore Diffusion Toggle", "OFF", "-", "@"))
    if not ax_in.physics.enable_pressure_drop:
        t1_rows.append(("Pressure Drop Toggle", "OFF", "-", "@"))

    for i, (label, val, unit, nfmt) in enumerate(t1_rows):
        r = 5 + i
        is_formula = isinstance(val, str) and val.startswith("=")
        for c_idx, cv in enumerate((label, val, unit), start=1):
            cell = ws_exec.cell(row=r, column=c_idx, value=cv)
            cell.border = BORDER_DATA
            if i % 2 == 1:
                cell.fill = FILL_ZEBRA
            cell.font = FONT_BOLD if (c_idx == 2 and is_formula) else FONT_BODY
            if c_idx == 2:
                cell.number_format = nfmt

    t1_last_row = 5 + len(t1_rows) - 1

    # -------------------------------------------------------------------------
    # TABLE 2 — Species & NIST Constants (5 cols: A..E)
    # -------------------------------------------------------------------------
    t2_sec_row = t1_last_row + 2
    t2_hdr_row = t2_sec_row + 1
    t2_first_sp_row = t2_hdr_row + 1

    _style_section_banner(ws_exec, t2_sec_row, "TABLE 2: SPECIES & NIST CONSTANTS", 5)
    _style_table_headers(ws_exec, t2_hdr_row, ["Species", "MW [g/mol]", "Stoich nu_i", "dHf_298 [kJ/mol]", "S_298 [J/(mol*K)]"])

    active_species = ["N2", "H2", "NH3"] + (["Ar"] if has_inert else [])
    sp_row_map: Dict[str, int] = {}
    for idx, sp_id in enumerate(active_species):
        r = t2_first_sp_row + idx
        sp_row_map[sp_id] = r
        sp = NIST_SPECIES_DB[sp_id]
        nu_i = cfg.stoichiometry.get(sp_id, 0.0)
        vals = [
            f"{sp.name} ({sp.chemical_formula})",
            sp.molar_mass_g_mol,
            nu_i,
            sp.standard_enthalpy_formation_298_j_mol / 1000.0,
            sp.standard_entropy_298_j_mol_k,
        ]
        for c_idx, v in enumerate(vals, start=1):
            cell = ws_exec.cell(row=r, column=c_idx, value=v)
            cell.border = BORDER_DATA
            cell.font = FONT_BODY
            if idx % 2 == 1:
                cell.fill = FILL_ZEBRA
            if c_idx == 2:
                cell.number_format = FMT_DEC6
            elif c_idx in (3, 4, 5):
                cell.number_format = FMT_DEC2

    t2_last_sp_row = t2_first_sp_row + len(active_species) - 1
    t2_stoich_row = t2_last_sp_row + 1
    ws_exec.cell(row=t2_stoich_row, column=1, value="Stoichiometric Mass Check").font = FONT_BOLD
    ws_exec.cell(row=t2_stoich_row, column=1).border = BORDER_DATA
    stoich_cell = ws_exec.cell(
        row=t2_stoich_row,
        column=2,
        value=f"=SUMPRODUCT(B{t2_first_sp_row}:B{t2_last_sp_row},C{t2_first_sp_row}:C{t2_last_sp_row})",
    )
    stoich_cell.font = FONT_BOLD
    stoich_cell.number_format = FMT_DEC6
    stoich_cell.border = BORDER_DATA
    u_stoich = ws_exec.cell(row=t2_stoich_row, column=3, value="g/mol_rxn")
    u_stoich.font = FONT_UNITS
    u_stoich.border = BORDER_DATA

    # -------------------------------------------------------------------------
    # TABLE 3 — Kinetics, Equilibrium & Reactor KPIs (All Live Formulas)
    # -------------------------------------------------------------------------
    t3_sec_row = t2_stoich_row + 2
    _style_section_banner(ws_exec, t3_sec_row, "TABLE 3: KINETICS, EQUILIBRIUM & REACTOR KPIs", 8)

    # Compact 2-row horizontal physical constants block (cols A..H)
    p1_row = t3_sec_row + 1
    p2_row = t3_sec_row + 2
    kf = cfg.forward_rate
    kr = cfg.reverse_rate
    d_eff_const = float(stations[0]["d_eff_m2_s"])

    param_cells = [
        (p1_row, 1, "A_f", False, "@"),
        (p1_row, 2, kf.pre_exponential_A, True, FMT_SCI),
        (p1_row, 3, "Ea_f [J/mol]", False, "@"),
        (p1_row, 4, kf.activation_energy_j_mol, True, FMT_DEC2),
        (p1_row, 5, "A_r", False, "@"),
        (p1_row, 6, kr.pre_exponential_A, True, FMT_SCI),
        (p1_row, 7, "Ea_r [J/mol]", False, "@"),
        (p1_row, 8, kr.activation_energy_j_mol, True, FMT_DEC2),
        (p2_row, 1, "R [J/(mol*K)]", False, "@"),
        (p2_row, 2, R_UNIVERSAL, True, FMT_DEC6),
        (p2_row, 3, "D_eff [m^2/s]", False, "@"),
        (p2_row, 4, d_eff_const, True, FMT_SCI),
        (p2_row, 5, "alpha", False, "@"),
        (p2_row, 6, cfg.equilibrium_spec.stoichiometric_power_to_kf_kr, True, FMT_DEC2),
        (p2_row, 7, "", False, "@"),
        (p2_row, 8, "", False, "@"),
    ]
    for r_i, c_i, val, is_num, nfmt in param_cells:
        c = ws_exec.cell(row=r_i, column=c_i, value=val if val != "" else None)
        c.border = BORDER_DATA
        c.fill = FILL_CONST
        c.font = FONT_BODY if is_num else FONT_BOLD
        c.number_format = nfmt

    # Kinetics Check Table (Inlet, Mid-Bed, Outlet)
    kc_hdr_row = p2_row + 1
    _style_table_headers(
        ws_exec,
        kc_hdr_row,
        ["Station", "T [K]", "k_f", "k_r", "K_eq (NIST)", "K_eq (Model)", "(kf/kr)^0.5", "Diff [%]"],
    )

    kc_first_row = kc_hdr_row + 1
    station_refs = [
        ("Inlet", 5, stations[0]["temperature_k"]),
        ("Mid-Bed", 10, stations[5]["temperature_k"]),
        ("Outlet", 15, stations[10]["temperature_k"]),
    ]
    for idx, (st_name, ax_r, st_t) in enumerate(station_refs):
        r = kc_first_row + idx
        kp_nist = cfg.equilibrium_spec.evaluate_kp_half_rxn_atm(st_t)["kp_nist_atm_inv"]
        vals = [
            st_name,
            f"=Axial_Profile!B{ax_r}",
            f"=$B${p1_row}*EXP(-$D${p1_row}/($B${p2_row}*B{r}))",
            f"=$F${p1_row}*EXP(-$H${p1_row}/($B${p2_row}*B{r}))",
            kp_nist,
            f"=10^(-2.691122*LOG10(B{r})-5.519265E-5*B{r}+1.848863E-7*(B{r}^2)+2001.6/B{r}+2.6899)",
            f"=(C{r}/D{r})^$F${p2_row}",
            f"=ABS(G{r}-F{r})/F{r}*100",
        ]
        for c_idx, v in enumerate(vals, start=1):
            c = ws_exec.cell(row=r, column=c_idx, value=v)
            c.border = BORDER_DATA
            c.font = FONT_BODY
            if idx % 2 == 1:
                c.fill = FILL_ZEBRA
            if c_idx == 2:
                c.number_format = FMT_DEC2
            elif c_idx in (3, 4, 5, 6, 7):
                c.number_format = FMT_SCI
            elif c_idx == 8:
                c.number_format = FMT_DEC2

    kc_outlet_row = kc_first_row + 2

    # Reactor Summary KPIs (3 columns: Metric | Value | Units)
    kpi_hdr_row = kc_outlet_row + 2
    _style_table_headers(ws_exec, kpi_hdr_row, ["Metric", "Value", "Units"])

    # Exact stoichiometric equilibrium conversion X_eq for N2 + 3 H2 <=> 2 NH3 at outlet (T_out, P_out)
    t_out = float(stations[10]["temperature_k"])
    p_out_bar = float(stations[10]["pressure_pa"]) / 1e5
    kp_out_model = cfg.equilibrium_spec.evaluate_kp_half_rxn_atm(t_out)["kp_dyson_atm_inv"]
    x_eq_out_pct = _solve_exact_nh3_equilibrium_conversion(
        kp_out_model, p_out_bar, ax_in.y_n2_inlet, ax_in.y_h2_inlet, ax_in.y_nh3_inlet
    ) * 100.0
    xeq_row = kpi_hdr_row + 2
    # Live Excel cross-check: Kp^2 - Qp^2 == 0 at X_eq
    xeq_val_ref = f"(B{xeq_row}/100)"
    qp2_formula = (
        f"((($B$10+2*$B$8*{xeq_val_ref})^2)*((1-2*$B$8*{xeq_val_ref})^2)"
        f"/($B$8*(1-{xeq_val_ref})*(($B$9-3*$B$8*{xeq_val_ref})^3)*((Axial_Profile!C15/1.01325)^2)))"
    )

    kpi_rows = [
        ("Outlet N2 Conversion", "=Axial_Profile!Q15", "%", FMT_DEC3),
        ("Equilibrium Conversion", x_eq_out_pct, "%", FMT_DEC3),
        ("Equilibrium Residual (Kp^2 - Qp^2)", f"=(F{kc_outlet_row}^2)-{qp2_formula}", "atm^-2", FMT_SCI),
        ("Pressure Drop dP", "=Axial_Profile!C5-Axial_Profile!C15", "bar", FMT_DEC4),
        ("Min Effectiveness eta", "=MIN(Axial_Profile!O5:O15)", "-", FMT_DEC4),
        ("Max Mass Balance Error", "=MAX(Axial_Profile!R5:R15)", "%", FMT_SCI),
    ]
    for idx, (metric, formula, unit, nfmt) in enumerate(kpi_rows):
        r = kpi_hdr_row + 1 + idx
        for c_idx, v in enumerate((metric, formula, unit), start=1):
            c = ws_exec.cell(row=r, column=c_idx, value=v)
            c.border = BORDER_DATA
            if idx % 2 == 1:
                c.fill = FILL_ZEBRA
            c.font = FONT_BOLD if c_idx == 2 else FONT_BODY
            if c_idx == 2:
                c.number_format = nfmt

    ws_exec.freeze_panes = "A5"
    _autofit_columns(ws_exec, min_width=10, max_width=28)
    _configure_landscape_fit(ws_exec)

    # =========================================================================
    # TAB 2: Axial_Profile (11 Stations: z/L = 0.0..1.0 | 18 Core Columns A..R)
    # =========================================================================
    ws_ax["A1"] = "SIM-CAT — AXIAL REACTOR PROFILE (z/L = 0.0 TO 1.0)"
    ws_ax["A1"].font = FONT_TITLE

    ax_headers = [
        "z/L", "T", "P", "dP",
        "F_N2", "F_H2", "F_NH3",
        "p_N2", "p_H2", "p_NH3",
        "k_f", "k_r", "r_intrinsic",
        "Thiele phi", "Effectiveness eta", "r_effective",
        "Conversion X", "Mass Balance Err",
    ]
    ax_units = [
        "-", "K", "bar", "bar",
        "mol/s", "mol/s", "mol/s",
        "bar", "bar", "bar",
        "kmol/(m3*h*atm1.5)", "kmol*atm0.5/(m3*h)", "mol/(kg*s)",
        "-", "-", "mol/(kg*s)",
        "%", "%",
    ]
    if d_eff_varies:
        ax_headers.append("D_eff")
        ax_units.append("m^2/s")

    _style_table_headers(ws_ax, 3, ax_headers, ax_units)

    # Executive_Audit cell references
    af_ref = f"Executive_Audit!$B${p1_row}"
    eaf_ref = f"Executive_Audit!$D${p1_row}"
    ar_ref = f"Executive_Audit!$F${p1_row}"
    ear_ref = f"Executive_Audit!$H${p1_row}"
    r_ref = f"Executive_Audit!$B${p2_row}"
    deff_const_ref = f"Executive_Audit!$D${p2_row}"

    mdot_ref = "Executive_Audit!$B$7"
    eps_b_ref = f"Executive_Audit!$B${eps_b_row}"
    dp_ref = f"Executive_Audit!$B${dp_row}"
    rho_cat_ref = f"Executive_Audit!$B${rho_cat_row}"
    psi_val = ax_in.pellet.pellet_shape_factor

    mw_n2_ref = f"Executive_Audit!$B${sp_row_map['N2']}"
    mw_h2_ref = f"Executive_Audit!$B${sp_row_map['H2']}"
    mw_nh3_ref = f"Executive_Audit!$B${sp_row_map['NH3']}"

    inert_molar_term = f"+Executive_Audit!$B${f_inert_row}" if has_inert and f_inert_row else ""
    inert_mass_term = (
        f"+Executive_Audit!$B${f_inert_row}*Executive_Audit!$B${sp_row_map['Ar']}"
        if has_inert and "Ar" in sp_row_map and f_inert_row
        else ""
    )

    for i, st in enumerate(stations):
        r = 5 + i
        p_bar = st["pressure_pa"] / 1e5

        # Textbook partial pressures in atm: H{r}/1.01325, I{r}/1.01325, J{r}/1.01325
        pn2_atm = f"(H{r}/1.01325)"
        ph2_atm = f"(I{r}/1.01325)"
        pnh3_atm = f"(J{r}/1.01325)"
        kp_expr = f"(10^(-2.691122*LOG10(B{r})-5.519265E-5*B{r}+1.848863E-7*(B{r}^2)+2001.6/B{r}+2.6899))"
        q_expr = f"({pnh3_atm}/(({pn2_atm}^0.5)*({ph2_atm}^1.5)))"
        core_rate_expr = f"2*K{r}*{pn2_atm}*({ph2_atm}^1.5)/{pnh3_atm}*(1-({q_expr}/{kp_expr})^2)"
        if ax_in.physics.reaction_mode == "synthesis":
            core_rate_expr = f"MAX(0,{core_rate_expr})"
        elif ax_in.physics.reaction_mode == "decomposition":
            core_rate_expr = f"MIN(0,{core_rate_expr})"

        r_int_formula = f"=({core_rate_expr})*1000/(3600*{rho_cat_ref}*(1-{eps_b_ref}))"

        deff_expr = f"S{r}" if d_eff_varies else deff_const_ref
        c_n2_bulk_expr = f"(H{r}*1E5/({r_ref}*B{r}))"
        psi_prefix = f"{psi_val}*" if abs(psi_val - 1.0) > 1e-12 else ""
        thiele_formula = f"=({psi_prefix}{dp_ref}/2)*SQRT((ABS(M{r})*{rho_cat_ref})/({deff_expr}*{c_n2_bulk_expr}))"

        if eta_toggle_row is not None:
            eta_formula = f'=IF(Executive_Audit!$B${eta_toggle_row}="OFF",1,(3/(N{r}^2))*(N{r}/TANH(N{r})-1))'
        else:
            eta_formula = f"=(3/(N{r}^2))*(N{r}/TANH(N{r})-1)"

        row_vals: List[Any] = [
            st["z_normalized"],
            st["temperature_k"],
            p_bar,
            f"=$C$5-C{r}",
            st["flow_n2_mol_s"],
            st["flow_h2_mol_s"],
            st["flow_nh3_mol_s"],
            f"=E{r}/(SUM(E{r}:G{r}){inert_molar_term})*C{r}",
            f"=F{r}/(SUM(E{r}:G{r}){inert_molar_term})*C{r}",
            f"=G{r}/(SUM(E{r}:G{r}){inert_molar_term})*C{r}",
            f"={af_ref}*EXP(-{eaf_ref}/({r_ref}*B{r}))",
            f"={ar_ref}*EXP(-{ear_ref}/({r_ref}*B{r}))",
            r_int_formula,
            thiele_formula,
            eta_formula,
            f"=M{r}*O{r}",
            f"=($E$5-E{r})/$E$5*100",
            f"=ABS((E{r}*{mw_n2_ref}+F{r}*{mw_h2_ref}+G{r}*{mw_nh3_ref}{inert_mass_term})/1000-{mdot_ref})/{mdot_ref}*100",
        ]
        if d_eff_varies:
            row_vals.append(st["d_eff_m2_s"])

        for c_idx, val in enumerate(row_vals, start=1):
            cell = ws_ax.cell(row=r, column=c_idx, value=val)
            cell.border = BORDER_DATA
            cell.font = FONT_BODY
            if i % 2 == 1:
                cell.fill = FILL_ZEBRA

            if c_idx == 1:
                cell.number_format = "0.0"
            elif c_idx == 2:
                cell.number_format = FMT_DEC2
            elif c_idx in (3, 4, 8, 9, 10, 14, 15):
                cell.number_format = FMT_DEC4
            elif c_idx in (5, 6, 7, 11, 12, 13, 16, 18, 19):
                cell.number_format = FMT_SCI
            elif c_idx == 17:
                cell.number_format = FMT_DEC3

    ws_ax.freeze_panes = "B5"
    _autofit_columns(ws_ax, min_width=10, max_width=20)
    _configure_landscape_fit(ws_ax)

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
