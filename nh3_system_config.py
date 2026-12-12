"""
Centralized Chemical & Kinetic Parameter Schema for Sim-Cat.

Currently provides the full Ammonia (N2 + 3 H2 <=> 2 NH3) catalytic system
configuration while keeping the base schema modular and extensible for future
reaction networks (e.g., MeOH synthesis, WGS, CH4 reforming).

Strictly separates, names, and tracks three parameter classes:
  1. Rate Constants (k_f, k_r): Arrhenius A * T^beta * exp(-Ea / RT)
  2. Adsorption Equilibrium Constants (K_ads,i): van 't Hoff K_0,i * exp(-dH_ads,i / RT)
  3. Overall Reaction Equilibrium Constant (K_eq): from Shomate/JANAF dG°(T) or empirical correlation
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Literal, Optional, Sequence

from species_registry import (
    NIST_SPECIES_DB,
    P_STANDARD_ATM_PA,
    P_STANDARD_BAR_PA,
    R_UNIVERSAL,
    evaluate_shomate_enthalpy,
    evaluate_shomate_entropy,
)

BasisTag = Literal["bar^-1", "Pa^-1", "atm^-1", "m^3/mol"]
EnergyUnit = Literal["J/mol", "kJ/mol", "cal/mol"]
ReactionMode = Literal["reversible", "synthesis", "decomposition"]
EquilibriumMethod = Literal["NIST_SHOMATE_GIBBS", "DYSON_EMPIRICAL_KP"]
KineticModelForm = Literal["DYSON_TEMKIN_PYZHEV", "LHHW_ADSORPTION_COUPLED"]
DiffusivityMode = Literal["USER_SUPPLIED", "BOSANQUET_AUTO"]


def _to_j_per_mol(value: float, unit: EnergyUnit) -> float:
    if unit == "J/mol":
        return value
    if unit == "kJ/mol":
        return value * 1000.0
    if unit == "cal/mol":
        return value * 4.184
    raise ValueError(f"Unsupported energy unit: {unit}")


def _pressure_basis_to_atm_factor(basis: BasisTag, temperature_k: float) -> float:
    """Multiplier converting K_ads(basis) * P_basis -> dimensionless when P is in atm."""
    if basis == "atm^-1":
        return 1.0
    if basis == "bar^-1":
        # 1 atm = 1.01325 bar => K[atm^-1] = K[bar^-1] * 1.01325
        return P_STANDARD_ATM_PA / P_STANDARD_BAR_PA
    if basis == "Pa^-1":
        return P_STANDARD_ATM_PA
    if basis == "m^3/mol":
        # K_c [m^3/mol] * C_i [mol/m^3] = K_c * (P_i / RT) => K[atm^-1] = K_c * P_atm / (R*T)
        return P_STANDARD_ATM_PA / (R_UNIVERSAL * max(temperature_k, 1.0))
    raise ValueError(f"Unsupported basis tag: {basis}")


@dataclass(frozen=True)
class RateConstantSpec:
    """Arrhenius rate constant specification: k(T) = A * T^beta * exp(-Ea / (R*T))."""

    name: str
    direction: Literal["forward", "reverse"]
    pre_exponential_A: float
    pre_exponential_units: str
    activation_energy: float
    activation_energy_units: EnergyUnit = "J/mol"
    temperature_exponent_beta: float = 0.0
    reference_source: str = ""
    is_proprietary_placeholder: bool = False
    notes: str = ""

    @property
    def activation_energy_j_mol(self) -> float:
        return _to_j_per_mol(self.activation_energy, self.activation_energy_units)

    def evaluate(self, temperature_k: float) -> float:
        T = max(temperature_k, 200.0)
        ea_j = self.activation_energy_j_mol
        t_term = (T ** self.temperature_exponent_beta) if self.temperature_exponent_beta != 0.0 else 1.0
        return self.pre_exponential_A * t_term * math.exp(-ea_j / (R_UNIVERSAL * T))


@dataclass(frozen=True)
class AdsorptionConstantSpec:
    """
    Species-specific surface adsorption equilibrium constant (van 't Hoff):
        K_ads,i(T) = K0_i * exp(-Delta_H_ads,i / (R * T))
    Exothermic chemisorption has Delta_H_ads,i < 0, so K_ads,i decreases with T.
    """

    species_id: str
    K0: float
    delta_H_ads: float
    enthalpy_units: EnergyUnit = "J/mol"
    basis: BasisTag = "bar^-1"
    exponent: float = 1.0
    reference_source: str = ""
    is_proprietary_placeholder: bool = False
    notes: str = ""

    @property
    def delta_H_ads_j_mol(self) -> float:
        return _to_j_per_mol(self.delta_H_ads, self.enthalpy_units)

    def evaluate(self, temperature_k: float) -> float:
        T = max(temperature_k, 200.0)
        dh_j = self.delta_H_ads_j_mol
        return self.K0 * math.exp(-dh_j / (R_UNIVERSAL * T))

    def evaluate_atm_basis(self, temperature_k: float) -> float:
        return self.evaluate(temperature_k) * _pressure_basis_to_atm_factor(self.basis, temperature_k)


@dataclass(frozen=True)
class EquilibriumConstantSpec:
    """
    Overall reaction equilibrium constant K_eq(T) specification.
    For NH3 system:
      - Half-reaction basis: 0.5 N2 + 1.5 H2 <=> NH3, K_p = p_NH3 / (p_N2^0.5 * p_H2^1.5) [atm^-1]
      - Full-reaction basis: N2 + 3 H2 <=> 2 NH3, K_eq_full = K_p^2 [atm^-2]
    stoichiometric_power_to_kf_kr defines p such that K_eq_comparison = (k_f / k_r)^p.
    """

    reaction_equation: str
    method: EquilibriumMethod = "NIST_SHOMATE_GIBBS"
    standard_pressure_pa: float = P_STANDARD_ATM_PA
    basis: Literal["atm^-1", "atm^-2", "bar^-1", "bar^-2", "Pa^-1", "Pa^-2"] = "atm^-1"
    stoichiometric_power_to_kf_kr: float = 0.5
    use_fugacity_correction: bool = False
    reference_source: str = "NIST-JANAF Shomate / Dyson & Baddour (1968)"

    def evaluate_kp_half_rxn_atm(self, temperature_k: float) -> Dict[str, float]:
        """
        Evaluates thermodynamic properties and K_p(T) for 0.5 N2 + 1.5 H2 <=> NH3 [atm^-1].
        Returns both NIST Shomate Gibbs K_p and Dyson empirical K_p for complete traceability.
        """
        T = min(max(temperature_k, 298.15), 1400.0)
        sp_nh3 = NIST_SPECIES_DB["NH3"]
        sp_n2 = NIST_SPECIES_DB["N2"]
        sp_h2 = NIST_SPECIES_DB["H2"]

        dh_nh3 = evaluate_shomate_enthalpy(sp_nh3, T) - evaluate_shomate_enthalpy(sp_nh3, 298.15)
        dh_n2 = evaluate_shomate_enthalpy(sp_n2, T) - evaluate_shomate_enthalpy(sp_n2, 298.15)
        dh_h2 = evaluate_shomate_enthalpy(sp_h2, T) - evaluate_shomate_enthalpy(sp_h2, 298.15)
        delta_hr = sp_nh3.standard_enthalpy_formation_298_j_mol + (dh_nh3 - 0.5 * dh_n2 - 1.5 * dh_h2)

        s_nh3 = evaluate_shomate_entropy(sp_nh3, T)
        s_n2 = evaluate_shomate_entropy(sp_n2, T)
        s_h2 = evaluate_shomate_entropy(sp_h2, T)
        delta_sr = s_nh3 - 0.5 * s_n2 - 1.5 * s_h2
        delta_gr = delta_hr - T * delta_sr

        kp_nist = math.exp(-delta_gr / (R_UNIVERSAL * T))

        log10_kp_dyson = (
            -2.691122 * math.log10(T)
            - 5.519265e-5 * T
            + 1.848863e-7 * (T ** 2)
            + (2001.6 / T)
            + 2.6899
        )
        kp_dyson = 10.0 ** log10_kp_dyson

        kp_active = kp_nist if self.method == "NIST_SHOMATE_GIBBS" else kp_dyson
        return {
            "temperature_k": T,
            "delta_hr_j_mol": delta_hr,
            "delta_sr_j_mol_k": delta_sr,
            "delta_gr_j_mol": delta_gr,
            "kp_nist_atm_inv": kp_nist,
            "kp_dyson_atm_inv": kp_dyson,
            "kp_active_atm_inv": kp_active,
        }


@dataclass(frozen=True)
class ThermodynamicConsistencyCheck:
    temperature_k: float
    keq_thermodynamic: float
    kf_value: float
    kr_value: float
    kinetic_ratio_to_power: float
    stoichiometric_power: float
    relative_error: float
    tolerance: float
    is_consistent: bool
    severity: Literal["OK", "WARNING", "CRITICAL"]
    message: str


@dataclass(frozen=True)
class CatalystPelletSpec:
    """Catalyst particle geometry and internal pore transport parameters."""

    particle_diameter_m: float = 0.00035
    pellet_shape_factor: float = 1.0  # 1.0 = sphere; < 1.0 for cylinder/extrudate/raschig
    pellet_porosity: float = 0.38
    pellet_tortuosity: float = 3.3
    mean_pore_diameter_m: float = 1.0e-8  # 10 nm mesopores (promoted Fe baseline)
    catalyst_density_kg_m3: float = 2750.0
    catalyst_thermal_cond_w_m_k: float = 1.35
    diffusivity_mode: DiffusivityMode = "BOSANQUET_AUTO"
    effective_diffusivity_override_m2_s: Optional[float] = None


@dataclass(frozen=True)
class SolverPhysicsFlags:
    """Toggle flags for ideal vs non-ideal transport/hydrodynamic comparisons."""

    reaction_mode: ReactionMode = "reversible"
    enable_pore_diffusion: bool = True
    enable_pressure_drop: bool = True
    use_real_gas_eos: bool = True
    thermodynamic_consistency_tolerance: float = 0.15  # 15% default tolerance


@dataclass
class ProprietaryKineticOverrides:
    """
    Clean placeholder/injection hook for proprietary catalyst kinetics,
    adsorption constants, and catalyst pellet specs.
    Set only the fields you wish to override; unspecified fields fall back to baseline.
    """

    forward_rate: Optional[RateConstantSpec] = None
    reverse_rate: Optional[RateConstantSpec] = None
    adsorption_constants: Optional[Dict[str, AdsorptionConstantSpec]] = None
    equilibrium_method: Optional[EquilibriumMethod] = None
    kinetic_model_form: Optional[KineticModelForm] = None
    epsilon_nh3_atm: Optional[float] = None


@dataclass
class CatalyticReactionSystemConfig:
    """Base modular schema for any heterogeneous catalytic reaction system."""

    system_id: str
    system_name: str
    reaction_equation: str
    stoichiometry: Dict[str, float]  # negative = reactant, positive = product
    species_ids: Sequence[str]
    forward_rate: RateConstantSpec
    reverse_rate: RateConstantSpec
    adsorption_constants: Dict[str, AdsorptionConstantSpec]
    equilibrium_spec: EquilibriumConstantSpec
    kinetic_model_form: KineticModelForm = "DYSON_TEMKIN_PYZHEV"
    epsilon_nh3_atm: float = 1e-4
    pellet_spec: CatalystPelletSpec = field(default_factory=CatalystPelletSpec)
    physics_flags: SolverPhysicsFlags = field(default_factory=SolverPhysicsFlags)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def check_thermodynamic_consistency(
        self,
        temperature_k: float,
        tolerance: Optional[float] = None,
    ) -> ThermodynamicConsistencyCheck:
        """
        Asserts consistency between K_eq(T) and (k_f(T)/k_r(T))^p within tolerance.
        Returns a structured ThermodynamicConsistencyCheck with severity and warning message.
        """
        tol = tolerance if tolerance is not None else self.physics_flags.thermodynamic_consistency_tolerance
        eq_info = self.equilibrium_spec.evaluate_kp_half_rxn_atm(temperature_k)
        keq_val = eq_info["kp_active_atm_inv"]
        kf_val = self.forward_rate.evaluate(temperature_k)
        kr_val = self.reverse_rate.evaluate(temperature_k)

        p = self.equilibrium_spec.stoichiometric_power_to_kf_kr
        if kr_val <= 0.0 or kf_val <= 0.0:
            return ThermodynamicConsistencyCheck(
                temperature_k=temperature_k,
                keq_thermodynamic=keq_val,
                kf_value=kf_val,
                kr_value=kr_val,
                kinetic_ratio_to_power=0.0,
                stoichiometric_power=p,
                relative_error=1.0,
                tolerance=tol,
                is_consistent=False,
                severity="CRITICAL",
                message=f"Invalid non-positive rate constant at T={temperature_k:.2f} K: kf={kf_val:.3e}, kr={kr_val:.3e}.",
            )

        ratio_pow = (kf_val / kr_val) ** p
        rel_err = abs(ratio_pow - keq_val) / max(abs(keq_val), 1e-30)
        is_ok = rel_err <= tol
        if is_ok:
            severity: Literal["OK", "WARNING", "CRITICAL"] = "OK"
            msg = (
                f"Thermodynamically consistent at {temperature_k:.2f} K: "
                f"(kf/kr)^{p} = {ratio_pow:.4e} vs K_eq = {keq_val:.4e} (diff {rel_err * 100:.2f}% <= {tol * 100:.1f}%)."
            )
        else:
            severity = "CRITICAL" if rel_err > max(tol * 3.0, 0.5) else "WARNING"
            msg = (
                f"THERMODYNAMIC CONSISTENCY VIOLATION at {temperature_k:.2f} K: "
                f"(kf/kr)^{p} = {ratio_pow:.4e} deviates from K_eq = {keq_val:.4e} by {rel_err * 100:.2f}% "
                f"(tolerance {tol * 100:.1f}%)."
            )

        return ThermodynamicConsistencyCheck(
            temperature_k=temperature_k,
            keq_thermodynamic=keq_val,
            kf_value=kf_val,
            kr_value=kr_val,
            kinetic_ratio_to_power=ratio_pow,
            stoichiometric_power=p,
            relative_error=rel_err,
            tolerance=tol,
            is_consistent=is_ok,
            severity=severity,
            message=msg,
        )

    def evaluate_kinetics_trace(self, temperature_k: float) -> Dict[str, Any]:
        """Evaluates all three decoupled parameter classes at temperature_k."""
        kf = self.forward_rate.evaluate(temperature_k)
        kr = self.reverse_rate.evaluate(temperature_k)
        k_ads = {
            sp: {
                "value": spec.evaluate(temperature_k),
                "value_atm_inv": spec.evaluate_atm_basis(temperature_k),
                "basis": spec.basis,
                "K0": spec.K0,
                "delta_H_ads_j_mol": spec.delta_H_ads_j_mol,
                "exponent": spec.exponent,
                "is_placeholder": spec.is_proprietary_placeholder,
            }
            for sp, spec in self.adsorption_constants.items()
        }
        eq = self.equilibrium_spec.evaluate_kp_half_rxn_atm(temperature_k)
        consistency = self.check_thermodynamic_consistency(temperature_k)
        return {
            "temperature_k": temperature_k,
            "k_f": kf,
            "k_f_units": self.forward_rate.pre_exponential_units,
            "k_r": kr,
            "k_r_units": self.reverse_rate.pre_exponential_units,
            "adsorption": k_ads,
            "equilibrium": eq,
            "consistency": asdict(consistency),
        }


def build_default_nh3_system_config(
    overrides: Optional[ProprietaryKineticOverrides] = None,
    pellet_spec: Optional[CatalystPelletSpec] = None,
    physics_flags: Optional[SolverPhysicsFlags] = None,
) -> CatalyticReactionSystemConfig:
    """
    Factory returning the modular Ammonia (N2 + 3 H2 <=> 2 NH3) reaction system configuration.
    Baseline literature kinetics match Dyson & Baddour (1968) / Temkin-Pyzhev (1940) already
    verified in src/lib/nistAmmoniaData.ts, with explicit adsorption equilibrium placeholders
    and clean proprietary override hooks.
    """
    default_kf = RateConstantSpec(
        name="k_f (NH3 Synthesis Forward Rate Constant)",
        direction="forward",
        pre_exponential_A=1.79e4,
        pre_exponential_units="kmol/(m^3_bed*h*atm^1.5)",
        activation_energy=87090.0,
        activation_energy_units="J/mol",
        temperature_exponent_beta=0.0,
        reference_source="Dyson & Baddour, Ind. Eng. Chem. Fundam. 7 (1968) 593-598",
        is_proprietary_placeholder=False,
        notes="Replace pre_exponential_A and activation_energy via ProprietaryKineticOverrides for proprietary catalyst.",
    )

    default_kr = RateConstantSpec(
        name="k_r (NH3 Decomposition Reverse Rate Constant)",
        direction="reverse",
        pre_exponential_A=2.57e16,
        pre_exponential_units="kmol*atm^0.5/(m^3_bed*h)",
        activation_energy=198300.0,
        activation_energy_units="J/mol",
        temperature_exponent_beta=0.0,
        reference_source="Dyson & Baddour, Ind. Eng. Chem. Fundam. 7 (1968) 593-598",
        is_proprietary_placeholder=False,
        notes="Thermodynamically linked to k_f via (k_f / k_r)^0.5 = K_p(T) for 0.5 N2 + 1.5 H2 <=> NH3.",
    )

    # Explicit van 't Hoff Adsorption Equilibrium Constants (K_ads,i = K0_i * exp(-dH_ads,i / RT))
    # Marked with explicit basis tags and placeholder flags so proprietary LHHW catalysts plug in cleanly.
    default_adsorption: Dict[str, AdsorptionConstantSpec] = {
        "NH3": AdsorptionConstantSpec(
            species_id="NH3",
            K0=1.0,
            delta_H_ads=0.0,
            enthalpy_units="J/mol",
            basis="atm^-1",
            exponent=1.0,
            reference_source="Temkin-Pyzhev strong-NH3-inhibition limit (effective p_NH3^-1 denominator) / LHHW Hook",
            is_proprietary_placeholder=True,
            notes="Placeholder hook for proprietary NH3 surface adsorption constant K_NH3 = K0*exp(-dH_ads/RT).",
        ),
        "N2": AdsorptionConstantSpec(
            species_id="N2",
            K0=1.0e-4,
            delta_H_ads=-35000.0,
            enthalpy_units="J/mol",
            basis="bar^-1",
            exponent=0.5,
            reference_source="Literature placeholder (dissociative N2 chemisorption on Fe)",
            is_proprietary_placeholder=True,
            notes="Placeholder hook for proprietary N2 adsorption constant K_N2.",
        ),
        "H2": AdsorptionConstantSpec(
            species_id="H2",
            K0=1.0e-3,
            delta_H_ads=-25000.0,
            enthalpy_units="J/mol",
            basis="bar^-1",
            exponent=0.5,
            reference_source="Literature placeholder (dissociative H2 chemisorption on Fe)",
            is_proprietary_placeholder=True,
            notes="Placeholder hook for proprietary H2 adsorption constant K_H2.",
        ),
    }

    eq_method: EquilibriumMethod = (
        overrides.equilibrium_method if (overrides and overrides.equilibrium_method) else "DYSON_EMPIRICAL_KP"
    )
    eq_spec = EquilibriumConstantSpec(
        reaction_equation="0.5 N2 + 1.5 H2 <=> NH3 (overall: N2 + 3 H2 <=> 2 NH3)",
        method=eq_method,
        standard_pressure_pa=P_STANDARD_ATM_PA,
        basis="atm^-1",
        stoichiometric_power_to_kf_kr=0.5,
        use_fugacity_correction=False,
    )

    kf = overrides.forward_rate if (overrides and overrides.forward_rate) else default_kf
    kr = overrides.reverse_rate if (overrides and overrides.reverse_rate) else default_kr
    ads = overrides.adsorption_constants if (overrides and overrides.adsorption_constants) else default_adsorption
    kin_form: KineticModelForm = (
        overrides.kinetic_model_form if (overrides and overrides.kinetic_model_form) else "DYSON_TEMKIN_PYZHEV"
    )
    eps_nh3 = overrides.epsilon_nh3_atm if (overrides and overrides.epsilon_nh3_atm is not None) else 1e-4

    return CatalyticReactionSystemConfig(
        system_id="nh3_haber_bosch",
        system_name="Ammonia Synthesis & Decomposition (NH3)",
        reaction_equation="N2 + 3 H2 <=> 2 NH3",
        stoichiometry={"N2": -1.0, "H2": -3.0, "NH3": 2.0, "Ar": 0.0, "CH4": 0.0, "He": 0.0},
        species_ids=("N2", "H2", "NH3", "Ar", "CH4", "He"),
        forward_rate=kf,
        reverse_rate=kr,
        adsorption_constants=ads,
        equilibrium_spec=eq_spec,
        kinetic_model_form=kin_form,
        epsilon_nh3_atm=eps_nh3,
        pellet_spec=pellet_spec or CatalystPelletSpec(),
        physics_flags=physics_flags or SolverPhysicsFlags(),
        metadata={
            "stoichiometric_basis_half_rxn": "0.5 N2 + 1.5 H2 <=> NH3",
            "stoichiometric_basis_full_rxn": "N2 + 3 H2 <=> 2 NH3",
            "extensible_registry_note": "Implement additional factories returning CatalyticReactionSystemConfig for new chemistries.",
        },
    )
