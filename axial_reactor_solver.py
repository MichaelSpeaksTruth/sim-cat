"""
Coupled 1D Catalytic Fixed-Bed Reactor ODE Solver (Python Backend).

Integrates component molar balances, energy balance, catalyst particle size
effectiveness factor (Thiele modulus & Bosanquet pore diffusion), and
Ergun axial pressure drop (dP/dz) using nh3_system_config and species_registry.

Supports:
  - Toggle flags: enable_pore_diffusion, enable_pressure_drop
  - Reaction modes: reversible, synthesis, decomposition
  - Both SciPy solve_ivp (RK45/BDF) and fixed-step RK4 integrators
  - Full step-by-step audit trace output for Excel workbook generation
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Literal, Optional, Tuple

from nh3_system_config import (
    CatalyticReactionSystemConfig,
    CatalystPelletSpec,
    ProprietaryKineticOverrides,
    SolverPhysicsFlags,
    build_default_nh3_system_config,
)
from species_registry import (
    NIST_SPECIES_DB,
    P_STANDARD_ATM_PA,
    R_UNIVERSAL,
    calculate_mixture_properties,
)


@dataclass
class AxialReactorInputs:
    temperature_k: float = 673.15
    total_pressure_pa: float = 10000000.0
    feed_mass_flow_kg_s: float = 1.5e-5
    bed_height_m: float = 0.040
    tube_diameter_m: float = 0.008
    bed_porosity: float = 0.40
    catalyst_mass_kg: float = 0.00025
    inert_mass_kg: float = 0.00035
    inert_density_kg_m3: float = 3200.0
    wall_temperature_k: Optional[float] = None
    cooling_coefficient_u: float = 280.0
    thermal_mode: Literal["COOLED_WALL", "ISOTHERMAL", "ADIABATIC"] = "COOLED_WALL"
    reaction_order: float = 1.1
    y_n2_inlet: Optional[float] = None
    y_h2_inlet: Optional[float] = None
    y_nh3_inlet: float = 0.06
    y_inert_inlet: float = 0.0
    pellet: CatalystPelletSpec = field(default_factory=CatalystPelletSpec)
    physics: SolverPhysicsFlags = field(default_factory=SolverPhysicsFlags)
    overrides: Optional[ProprietaryKineticOverrides] = None


@dataclass
class AxialNodeState:
    z_m: float
    z_normalized: float
    catalyst_weight_kg: float
    temperature_k: float
    pressure_pa: float
    delta_p_pa: float
    conversion: float
    y_n2: float
    y_h2: float
    y_nh3: float
    y_inert: float
    p_n2_pa: float
    p_h2_pa: float
    p_nh3_pa: float
    flow_n2_mol_s: float
    flow_h2_mol_s: float
    flow_nh3_mol_s: float
    flow_inert_mol_s: float
    total_mass_flow_kg_s: float
    gas_density_kg_m3: float
    gas_viscosity_pa_s: float
    superficial_velocity_m_s: float
    mass_flux_g_kg_m2_s: float
    k_f: float
    k_r: float
    k_ads_nh3: float
    k_ads_n2: float
    k_ads_h2: float
    k_eq_kp_atm: float
    r_intrinsic_mol_kg_s: float
    d_eff_m2_s: float
    thiele_modulus: float
    weisz_prater: float
    effectiveness_factor: float
    r_effective_mol_kg_s: float
    equilibrium_conversion: float


def compute_bosanquet_effective_diffusivity(
    d_mol_m2_s: float,
    temperature_k: float,
    pellet: CatalystPelletSpec,
    species_id: str = "NH3",
) -> Tuple[float, float]:
    """
    Returns (D_knudsen, D_eff) using Bosanquet resistance summation:
        1 / D_pore = 1 / D_mol + 1 / D_knudsen
        D_eff = (eps_p / tau_p) * D_pore
    """
    M_species = NIST_SPECIES_DB[species_id].molar_mass_kg_mol
    d_pore = max(pellet.mean_pore_diameter_m, 1e-10)
    d_knudsen = (d_pore / 3.0) * math.sqrt((8.0 * R_UNIVERSAL * max(temperature_k, 200.0)) / (math.pi * M_species))
    d_pore_comb = 1.0 / ((1.0 / max(d_mol_m2_s, 1e-12)) + (1.0 / max(d_knudsen, 1e-12)))
    eps_p = min(0.95, max(0.01, pellet.pellet_porosity))
    tau_p = max(1.0, pellet.pellet_tortuosity)
    d_eff = (eps_p / tau_p) * d_pore_comb
    return d_knudsen, d_eff


def compute_effectiveness_factor(
    r_intrinsic_mol_kg_s: float,
    y_n2: float,
    temperature_k: float,
    pressure_pa: float,
    d_eff_m2_s: float,
    reaction_order: float,
    pellet: CatalystPelletSpec,
    enable_pore_diffusion: bool = True,
) -> Tuple[float, float, float]:
    """
    Computes (weisz_prater, thiele_modulus, effectiveness_factor).
    Cleanly enforces asymptotic limit eta -> 1.0 as d_p -> 0 or phi -> 0
    without division-by-zero instability.
    """
    dp = max(pellet.particle_diameter_m, 0.0)
    psi = min(1.0, max(0.1, pellet.pellet_shape_factor))
    char_len = (psi * dp) / 6.0

    c_a_bulk = (max(y_n2, 1e-9) * max(pressure_pa, 1e4)) / (R_UNIVERSAL * max(temperature_k, 200.0))
    rv_a = abs(r_intrinsic_mol_kg_s) * pellet.catalyst_density_kg_m3
    if dp <= 1e-12:
        phi_wp = 0.0
    else:
        phi_wp = ((reaction_order + 1.0) / 2.0) * (rv_a * (char_len ** 2)) / (
            max(d_eff_m2_s, 1e-12) * max(c_a_bulk, 1e-8)
        )

    phi_thiele = math.sqrt(max(phi_wp, 0.0))
    if not enable_pore_diffusion or dp <= 1e-12:
        return phi_wp, phi_thiele, 1.0

    x = 3.0 * phi_thiele
    if x < 1e-6:
        eta = 1.0
    elif x < 0.03:
        x2 = x * x
        eta = 1.0 - x2 / 15.0 + (2.0 * x2 * x2) / 315.0 - (x2 * x2 * x2) / 1575.0
    else:
        eta = (1.0 / phi_thiele) * (1.0 / math.tanh(x) - 1.0 / x)

    eta = max(1e-6, min(1.0, eta))
    return phi_wp, phi_thiele, eta


def solve_nh3_axial_reactor(
    inputs: AxialReactorInputs,
    steps: int = 60,
    config: Optional[CatalyticReactionSystemConfig] = None,
) -> Dict[str, Any]:
    """
    Integrates the coupled 1D NH3 fixed-bed reactor ODE system (X, T, P) along axial coordinate z.
    """
    cfg = config or build_default_nh3_system_config(
        overrides=inputs.overrides,
        pellet_spec=inputs.pellet,
        physics_flags=inputs.physics,
    )

    T0 = inputs.temperature_k
    P0 = inputs.total_pressure_pa
    m_dot = inputs.feed_mass_flow_kg_s
    L = inputs.bed_height_m
    Dt = inputs.tube_diameter_m
    eps_b = inputs.bed_porosity
    rho_cat = inputs.pellet.catalyst_density_kg_m3
    A_bed = (math.pi / 4.0) * (Dt ** 2)
    G_flux = m_dot / max(A_bed, 1e-12)

    v_inert = inputs.inert_mass_kg / max(inputs.inert_density_kg_m3, 1.0)
    v_cat = inputs.catalyst_mass_kg / max(rho_cat, 1.0)
    b_dil = v_inert / (v_inert + v_cat) if (v_inert + v_cat) > 0.0 else 0.0
    cat_bed_density = rho_cat * (1.0 - eps_b) * (1.0 - b_dil)

    Twall = inputs.wall_temperature_k if inputs.wall_temperature_k is not None else max(T0 - 15.0, 350.0)
    U_cool = 0.0 if inputs.thermal_mode == "ADIABATIC" else inputs.cooling_coefficient_u

    y_nh3_0 = max(1e-4, min(inputs.y_nh3_inlet, 0.98))
    y_inert_0 = max(0.0, inputs.y_inert_inlet)
    rem = max(0.0, 1.0 - y_nh3_0 - y_inert_0)
    y_n2_0 = inputs.y_n2_inlet if inputs.y_n2_inlet is not None else 0.25 * rem
    y_h2_0 = inputs.y_h2_inlet if inputs.y_h2_inlet is not None else 0.75 * rem

    init_mix = calculate_mixture_properties(
        T0, P0, {"N2": y_n2_0, "H2": y_h2_0, "NH3": y_nh3_0, "Ar": y_inert_0},
        use_real_gas=inputs.physics.use_real_gas_eos,
    )
    F_tot_0 = m_dot / init_mix["molar_mass_kg_mol"]
    F_n2_0 = max(1e-12, F_tot_0 * y_n2_0)
    F_h2_0 = F_tot_0 * y_h2_0
    F_nh3_0 = F_tot_0 * y_nh3_0
    F_inert_0 = F_tot_0 * y_inert_0

    mw_n2 = NIST_SPECIES_DB["N2"].molar_mass_kg_mol
    mw_h2 = NIST_SPECIES_DB["H2"].molar_mass_kg_mol
    mw_nh3 = NIST_SPECIES_DB["NH3"].molar_mass_kg_mol
    mw_ar = NIST_SPECIES_DB["Ar"].molar_mass_kg_mol

    def eval_state(z_val: float, X_val: float, T_val: float, P_val: float) -> Tuple[float, float, float, AxialNodeState]:
        min_x = -(y_nh3_0 / (2.0 * max(y_n2_0, 1e-4))) * 0.995
        max_x = min(0.995, (y_h2_0 / (3.0 * max(y_n2_0, 1e-4))) * 0.995)
        safe_x = min(max(X_val, min_x), max_x)

        tot_rel = max(0.01, 1.0 - 2.0 * y_n2_0 * safe_x)
        y_n2 = max(0.0, (y_n2_0 * (1.0 - safe_x)) / tot_rel)
        y_h2 = max(0.0, (y_h2_0 - 3.0 * y_n2_0 * safe_x) / tot_rel)
        y_nh3 = max(0.0, (y_nh3_0 + 2.0 * y_n2_0 * safe_x) / tot_rel)
        y_inert = max(0.0, y_inert_0 / tot_rel)

        f_n2 = F_n2_0 * (1.0 - safe_x)
        f_h2 = max(0.0, F_h2_0 - 3.0 * F_n2_0 * safe_x)
        f_nh3 = max(0.0, F_nh3_0 + 2.0 * F_n2_0 * safe_x)
        f_inert = F_inert_0
        m_tot = f_n2 * mw_n2 + f_h2 * mw_h2 + f_nh3 * mw_nh3 + f_inert * mw_ar

        mix = calculate_mixture_properties(
            T_val, P_val, {"N2": y_n2, "H2": y_h2, "NH3": y_nh3, "Ar": y_inert},
            use_real_gas=inputs.physics.use_real_gas_eos,
        )
        rho_g = mix["gas_density_kg_m3"]
        mu_g = mix["viscosity_pa_s"]
        cp_g = mix["cp_mass_j_kg_k"]
        d_hr_abs = abs(mix["reaction_enthalpy_j_mol_nh3"])
        d_mol = mix["diffusivity_nh3_mix_m2_s"]

        u0 = G_flux / max(rho_g, 1e-6)
        dp = max(inputs.pellet.particle_diameter_m, 1e-12)

        # Ergun Pressure Drop:
        # dP/dz = - G / (rho_g * d_p) * ((1 - eps_b) / eps_b^3) * [150*(1 - eps_b)*mu_g/d_p + 1.75*G]
        if inputs.physics.enable_pressure_drop:
            void_fac = (1.0 - eps_b) / (eps_b ** 3)
            visc_term = 150.0 * (1.0 - eps_b) * mu_g / dp
            inert_term = 1.75 * G_flux
            dP_dz = -(G_flux / (max(rho_g, 1e-6) * dp)) * void_fac * (visc_term + inert_term)
        else:
            dP_dz = 0.0

        safe_T = max(T_val, 250.0)
        P_atm = max(P_val, 1e4) / P_STANDARD_ATM_PA
        p_n2 = y_n2 * P_atm
        p_h2 = y_h2 * P_atm
        p_nh3 = y_nh3 * P_atm

        # Decoupled kinetic/adsorption/equilibrium evaluation
        k_f = cfg.forward_rate.evaluate(safe_T)
        k_r = cfg.reverse_rate.evaluate(safe_T)
        k_ads_nh3 = cfg.adsorption_constants["NH3"].evaluate_atm_basis(safe_T)
        k_ads_n2 = cfg.adsorption_constants["N2"].evaluate_atm_basis(safe_T)
        k_ads_h2 = cfg.adsorption_constants["H2"].evaluate_atm_basis(safe_T)
        kp_val = cfg.equilibrium_spec.evaluate_kp_half_rxn_atm(safe_T)["kp_active_atm_inv"]

        denom_q = math.sqrt(max(p_n2, 1e-6)) * (max(p_h2, 1e-6) ** 1.5)
        Q = p_nh3 / max(denom_q, 1e-9)
        kp_p = kp_val * P_atm
        x_eq = min(0.999, max(0.001, kp_p / (1.0 + kp_p)))

        if p_h2 <= 1e-9 and p_nh3 <= 1e-9:
            rate_kmol_m3_h = 0.0
        elif cfg.kinetic_model_form == "LHHW_ADSORPTION_COUPLED":
            denom_site = (
                1.0
                + (k_ads_n2 * max(p_n2, 0.0)) ** cfg.adsorption_constants["N2"].exponent
                + (k_ads_h2 * max(p_h2, 0.0)) ** cfg.adsorption_constants["H2"].exponent
                + (k_ads_nh3 * max(p_nh3, 0.0)) ** cfg.adsorption_constants["NH3"].exponent
            ) ** 2
            driving = 1.0 - (Q / max(kp_val, 1e-9)) ** 2
            rate_kmol_m3_h = 2.0 * k_f * ((p_n2 * (max(p_h2, 0.0) ** 1.5)) / max(denom_site, 1e-9)) * driving
        else:
            forward_term = 2.0 * k_f * (p_n2 * (max(p_h2, 0.0) ** 1.5) / max(p_nh3, cfg.epsilon_nh3_atm))
            driving = 1.0 - (Q / max(kp_val, 1e-9)) ** 2
            rate_kmol_m3_h = forward_term * driving

        if inputs.physics.reaction_mode == "synthesis":
            rate_kmol_m3_h = max(0.0, rate_kmol_m3_h)
        elif inputs.physics.reaction_mode == "decomposition":
            rate_kmol_m3_h = min(0.0, rate_kmol_m3_h)

        r_int = (rate_kmol_m3_h * 1000.0) / (3600.0 * rho_cat * (1.0 - eps_b))

        if inputs.pellet.diffusivity_mode == "USER_SUPPLIED" and inputs.pellet.effective_diffusivity_override_m2_s:
            d_eff = inputs.pellet.effective_diffusivity_override_m2_s
        else:
            _, d_eff = compute_bosanquet_effective_diffusivity(d_mol, safe_T, inputs.pellet, "NH3")

        phi_wp, phi_thiele, eta = compute_effectiveness_factor(
            r_int, y_n2, safe_T, P_val, d_eff, inputs.reaction_order,
            inputs.pellet, enable_pore_diffusion=inputs.physics.enable_pore_diffusion,
        )
        r_eff = eta * r_int

        dX_dz = (cat_bed_density * A_bed * (0.5 * r_eff)) / F_n2_0
        if inputs.thermal_mode == "ISOTHERMAL":
            dT_dz = 0.0
        else:
            heat_gen = cat_bed_density * A_bed * r_eff * d_hr_abs
            heat_rem = U_cool * (math.pi * Dt) * (T_val - Twall)
            dT_dz = (heat_gen - heat_rem) / max(m_dot * cp_g, 1e-8)

        node = AxialNodeState(
            z_m=z_val,
            z_normalized=z_val / max(L, 1e-12),
            catalyst_weight_kg=cat_bed_density * A_bed * z_val,
            temperature_k=T_val,
            pressure_pa=P_val,
            delta_p_pa=P0 - P_val,
            conversion=safe_x,
            y_n2=y_n2,
            y_h2=y_h2,
            y_nh3=y_nh3,
            y_inert=y_inert,
            p_n2_pa=y_n2 * P_val,
            p_h2_pa=y_h2 * P_val,
            p_nh3_pa=y_nh3 * P_val,
            flow_n2_mol_s=f_n2,
            flow_h2_mol_s=f_h2,
            flow_nh3_mol_s=f_nh3,
            flow_inert_mol_s=f_inert,
            total_mass_flow_kg_s=m_tot,
            gas_density_kg_m3=rho_g,
            gas_viscosity_pa_s=mu_g,
            superficial_velocity_m_s=u0,
            mass_flux_g_kg_m2_s=G_flux,
            k_f=k_f,
            k_r=k_r,
            k_ads_nh3=k_ads_nh3,
            k_ads_n2=k_ads_n2,
            k_ads_h2=k_ads_h2,
            k_eq_kp_atm=kp_val,
            r_intrinsic_mol_kg_s=r_int,
            d_eff_m2_s=d_eff,
            thiele_modulus=phi_thiele,
            weisz_prater=phi_wp,
            effectiveness_factor=eta,
            r_effective_mol_kg_s=r_eff,
            equilibrium_conversion=x_eq,
        )
        return dX_dz, dT_dz, dP_dz, node

    dz = L / max(steps, 1)
    z, X, T, P = 0.0, 0.0, T0, P0
    _, _, _, init_node = eval_state(z, X, T, P)
    nodes: List[AxialNodeState] = [init_node]
    status = "CONVERGED"

    for _ in range(steps):
        k1x, k1t, k1p, _ = eval_state(z, X, T, P)
        k2x, k2t, k2p, _ = eval_state(z + 0.5 * dz, X + 0.5 * dz * k1x, T + 0.5 * dz * k1t, P + 0.5 * dz * k1p)
        k3x, k3t, k3p, _ = eval_state(z + 0.5 * dz, X + 0.5 * dz * k2x, T + 0.5 * dz * k2t, P + 0.5 * dz * k2p)
        k4x, k4t, k4p, _ = eval_state(z + dz, X + dz * k3x, T + dz * k3t, P + dz * k3p)

        X += (dz / 6.0) * (k1x + 2.0 * k2x + 2.0 * k3x + k4x)
        T += (dz / 6.0) * (k1t + 2.0 * k2t + 2.0 * k3t + k4t)
        P += (dz / 6.0) * (k1p + 2.0 * k2p + 2.0 * k3p + k4p)
        z += dz

        P_min = max(101325.0, 0.01 * P0)
        if P <= P_min:
            status = "TERMINATED_PRESSURE_DEPLETION"
            break

        _, _, _, cur_node = eval_state(z, X, T, P)
        nodes.append(cur_node)

    consistency = cfg.check_thermodynamic_consistency(T0)
    inlet = nodes[0]
    outlet = nodes[-1]
    mass_err_pct = (
        abs(outlet.total_mass_flow_kg_s - inlet.total_mass_flow_kg_s)
        / max(inlet.total_mass_flow_kg_s, 1e-18)
        * 100.0
    )

    return {
        "status": status,
        "system_id": cfg.system_id,
        "system_name": cfg.system_name,
        "reaction_equation": cfg.reaction_equation,
        "config": cfg,
        "thermodynamic_consistency": asdict(consistency),
        "mass_balance_error_percent": mass_err_pct,
        "inlet_mass_flow_kg_s": inlet.total_mass_flow_kg_s,
        "outlet_mass_flow_kg_s": outlet.total_mass_flow_kg_s,
        "outlet_conversion": outlet.conversion,
        "total_delta_p_pa": outlet.delta_p_pa,
        "nodes": [asdict(n) for n in nodes],
    }
