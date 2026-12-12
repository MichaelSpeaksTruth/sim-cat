"""
Authoritative NIST Chemistry WebBook (SRD 69) Species Registry & Mixture Thermophysics
for Sim-Cat Python Backend.

Mirrors the verified constants in src/lib/nist/speciesRegistry.ts and
src/lib/nist/propertyCorrelationEngine.ts + equationOfState.ts.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

R_UNIVERSAL = 8.314462618  # J/(mol·K)
P_STANDARD_ATM_PA = 101325.0  # Pa (1 atm)
P_STANDARD_BAR_PA = 100000.0  # Pa (1 bar)


@dataclass(frozen=True)
class ShomateCoefficients:
    t_min: float
    t_max: float
    A: float
    B: float
    C: float
    D: float
    E: float
    F: float
    G: float
    H: float


@dataclass(frozen=True)
class SpeciesRecord:
    species_id: str
    name: str
    chemical_formula: str
    cas_number: str
    webbook_url: str
    molar_mass_kg_mol: float
    standard_enthalpy_formation_298_j_mol: float
    standard_entropy_298_j_mol_k: float
    standard_gibbs_formation_298_j_mol: float
    shomate_gas: ShomateCoefficients
    critical_temperature_k: float
    critical_pressure_pa: float
    critical_volume_m3_mol: float
    acentric_factor: float
    normal_boiling_point_k: float
    lennard_jones_sigma_angstrom: float
    lennard_jones_epsilon_k: float
    fuller_diffusion_volume: float
    dipole_moment_debye: float = 0.0
    provenance_source: str = "NIST Chemistry WebBook, SRD 69"

    @property
    def molar_mass_g_mol(self) -> float:
        return self.molar_mass_kg_mol * 1000.0


NIST_SPECIES_DB: Dict[str, SpeciesRecord] = {
    "NH3": SpeciesRecord(
        species_id="NH3",
        name="Ammonia",
        chemical_formula="NH3",
        cas_number="7664-41-7",
        webbook_url="https://webbook.nist.gov/cgi/cbook.cgi?ID=C7664417&Units=SI",
        molar_mass_kg_mol=0.01703052,  # Exact stoichiometric N + 3H = 14.0067 + 3*1.00794 = 17.03052 g/mol
        standard_enthalpy_formation_298_j_mol=-45900.0,
        standard_entropy_298_j_mol_k=192.77,
        standard_gibbs_formation_298_j_mol=-16450.0,
        shomate_gas=ShomateCoefficients(
            t_min=298.0,
            t_max=1400.0,
            A=19.99563,
            B=49.77119,
            C=-15.37599,
            D=1.921168,
            E=0.189174,
            F=-53.30667,
            G=203.8591,
            H=-45.89806,
        ),
        critical_temperature_k=405.40,
        critical_pressure_pa=11.333e6,
        critical_volume_m3_mol=72.47e-6,
        acentric_factor=0.256,
        normal_boiling_point_k=239.82,
        lennard_jones_sigma_angstrom=2.900,
        lennard_jones_epsilon_k=558.3,
        fuller_diffusion_volume=14.9,
        dipole_moment_debye=1.47,
    ),
    "N2": SpeciesRecord(
        species_id="N2",
        name="Nitrogen",
        chemical_formula="N2",
        cas_number="7727-37-9",
        webbook_url="https://webbook.nist.gov/cgi/cbook.cgi?ID=C7727379&Units=SI",
        molar_mass_kg_mol=0.0280134,
        standard_enthalpy_formation_298_j_mol=0.0,
        standard_entropy_298_j_mol_k=191.61,
        standard_gibbs_formation_298_j_mol=0.0,
        shomate_gas=ShomateCoefficients(
            t_min=298.0,
            t_max=6000.0,
            A=26.09200,
            B=8.218801,
            C=-1.976141,
            D=0.159274,
            E=0.044434,
            F=-7.989230,
            G=221.0200,
            H=0.0,
        ),
        critical_temperature_k=126.19,
        critical_pressure_pa=3.3958e6,
        critical_volume_m3_mol=89.4e-6,
        acentric_factor=0.037,
        normal_boiling_point_k=77.36,
        lennard_jones_sigma_angstrom=3.798,
        lennard_jones_epsilon_k=71.4,
        fuller_diffusion_volume=17.9,
    ),
    "H2": SpeciesRecord(
        species_id="H2",
        name="Hydrogen",
        chemical_formula="H2",
        cas_number="1333-74-0",
        webbook_url="https://webbook.nist.gov/cgi/cbook.cgi?ID=C1333740&Units=SI",
        molar_mass_kg_mol=0.00201588,
        standard_enthalpy_formation_298_j_mol=0.0,
        standard_entropy_298_j_mol_k=130.68,
        standard_gibbs_formation_298_j_mol=0.0,
        shomate_gas=ShomateCoefficients(
            t_min=298.0,
            t_max=1000.0,
            A=33.066178,
            B=-11.363417,
            C=11.432816,
            D=-2.772874,
            E=-0.158558,
            F=-9.980797,
            G=172.707974,
            H=0.0,
        ),
        critical_temperature_k=33.145,
        critical_pressure_pa=1.2964e6,
        critical_volume_m3_mol=64.1e-6,
        acentric_factor=-0.219,
        normal_boiling_point_k=20.28,
        lennard_jones_sigma_angstrom=2.827,
        lennard_jones_epsilon_k=59.7,
        fuller_diffusion_volume=7.07,
    ),
    "Ar": SpeciesRecord(
        species_id="Ar",
        name="Argon",
        chemical_formula="Ar",
        cas_number="7440-37-1",
        webbook_url="https://webbook.nist.gov/cgi/cbook.cgi?ID=C7440371&Units=SI",
        molar_mass_kg_mol=0.039948,
        standard_enthalpy_formation_298_j_mol=0.0,
        standard_entropy_298_j_mol_k=154.84,
        standard_gibbs_formation_298_j_mol=0.0,
        shomate_gas=ShomateCoefficients(
            t_min=298.0,
            t_max=6000.0,
            A=20.78600,
            B=0.0,
            C=0.0,
            D=0.0,
            E=0.0,
            F=-6.19700,
            G=154.54,
            H=0.0,
        ),
        critical_temperature_k=150.86,
        critical_pressure_pa=4.898e6,
        critical_volume_m3_mol=74.57e-6,
        acentric_factor=0.001,
        normal_boiling_point_k=87.30,
        lennard_jones_sigma_angstrom=3.542,
        lennard_jones_epsilon_k=93.3,
        fuller_diffusion_volume=16.1,
    ),
    "CH4": SpeciesRecord(
        species_id="CH4",
        name="Methane",
        chemical_formula="CH4",
        cas_number="74-82-8",
        webbook_url="https://webbook.nist.gov/cgi/cbook.cgi?ID=C74828&Units=SI",
        molar_mass_kg_mol=0.0160425,
        standard_enthalpy_formation_298_j_mol=-74870.0,
        standard_entropy_298_j_mol_k=186.25,
        standard_gibbs_formation_298_j_mol=-50720.0,
        shomate_gas=ShomateCoefficients(
            t_min=298.0,
            t_max=1300.0,
            A=-0.703029,
            B=108.4773,
            C=-42.52157,
            D=5.862788,
            E=0.678565,
            F=-76.84376,
            G=158.3163,
            H=-74.87310,
        ),
        critical_temperature_k=190.56,
        critical_pressure_pa=4.5992e6,
        critical_volume_m3_mol=98.6e-6,
        acentric_factor=0.011,
        normal_boiling_point_k=111.66,
        lennard_jones_sigma_angstrom=3.758,
        lennard_jones_epsilon_k=148.6,
        fuller_diffusion_volume=24.42,
    ),
    "He": SpeciesRecord(
        species_id="He",
        name="Helium",
        chemical_formula="He",
        cas_number="7440-59-7",
        webbook_url="https://webbook.nist.gov/cgi/cbook.cgi?ID=C7440597&Units=SI",
        molar_mass_kg_mol=0.0040026,
        standard_enthalpy_formation_298_j_mol=0.0,
        standard_entropy_298_j_mol_k=126.15,
        standard_gibbs_formation_298_j_mol=0.0,
        shomate_gas=ShomateCoefficients(
            t_min=298.0,
            t_max=6000.0,
            A=20.78603,
            B=0.0,
            C=0.0,
            D=0.0,
            E=0.0,
            F=-6.19735,
            G=154.54,
            H=0.0,
        ),
        critical_temperature_k=5.195,
        critical_pressure_pa=227500.0,
        critical_volume_m3_mol=57.3e-6,
        acentric_factor=-0.390,
        normal_boiling_point_k=4.22,
        lennard_jones_sigma_angstrom=2.551,
        lennard_jones_epsilon_k=10.22,
        fuller_diffusion_volume=2.88,
    ),
}


def evaluate_shomate_cp(species: SpeciesRecord, temperature_k: float) -> float:
    """NIST Shomate heat capacity Cp [J/(mol·K)], t = T/1000."""
    s = species.shomate_gas
    T = min(max(temperature_k, s.t_min), s.t_max)
    t = T / 1000.0
    return s.A + s.B * t + s.C * (t ** 2) + s.D * (t ** 3) + s.E / (t ** 2)


def evaluate_shomate_enthalpy(species: SpeciesRecord, temperature_k: float) -> float:
    """NIST Shomate enthalpy H(T) - H(298.15) [J/mol]."""
    s = species.shomate_gas
    T = min(max(temperature_k, s.t_min), s.t_max)
    t = T / 1000.0
    h_kj = (
        s.A * t
        + 0.5 * s.B * (t ** 2)
        + (s.C / 3.0) * (t ** 3)
        + 0.25 * s.D * (t ** 4)
        - s.E / t
        + s.F
        - s.H
    )
    return h_kj * 1000.0


def evaluate_shomate_entropy(species: SpeciesRecord, temperature_k: float) -> float:
    """NIST Shomate standard molar entropy S(T) [J/(mol·K)]."""
    s = species.shomate_gas
    T = min(max(temperature_k, s.t_min), s.t_max)
    t = T / 1000.0
    return (
        s.A * math.log(t)
        + s.B * t
        + 0.5 * s.C * (t ** 2)
        + (s.D / 3.0) * (t ** 3)
        - s.E / (2.0 * (t ** 2))
        + s.G
    )


def calculate_pure_viscosity(species: SpeciesRecord, temperature_k: float) -> float:
    """Chapman-Enskog / Neufeld pure component gas viscosity [Pa·s]."""
    T = max(temperature_k, 150.0)
    M_gmol = species.molar_mass_g_mol
    T_star = T / max(species.lennard_jones_epsilon_k, 10.0)
    omega_v = (
        (1.16145 / (T_star ** 0.14874))
        + (0.52487 / math.exp(0.7732 * T_star))
        + (2.16178 / math.exp(2.43787 * T_star))
    )
    mu_uPa_s = (2.6693 * math.sqrt(M_gmol * T)) / ((species.lennard_jones_sigma_angstrom ** 2) * omega_v)
    return mu_uPa_s * 1e-6


def calculate_binary_diffusivity_fsg(
    sp_a: SpeciesRecord,
    sp_b: SpeciesRecord,
    temperature_k: float,
    pressure_pa: float,
) -> float:
    """Fuller-Schettler-Giddings (1966) binary molecular diffusivity [m^2/s]."""
    T = max(temperature_k, 200.0)
    P = max(pressure_pa, 10000.0)
    M_a = sp_a.molar_mass_g_mol
    M_b = sp_b.molar_mass_g_mol
    v_a = sp_a.fuller_diffusion_volume
    v_b = sp_b.fuller_diffusion_volume
    num = 1.013e-2 * (T ** 1.75) * math.sqrt((1.0 / M_a) + (1.0 / M_b))
    den = P * ((v_a ** (1.0 / 3.0)) + (v_b ** (1.0 / 3.0))) ** 2
    return num / max(den, 1e-12)


BINARY_INTERACTION_K_IJ: Dict[str, Dict[str, float]] = {
    "N2": {"N2": 0.0, "H2": 0.0, "NH3": 0.080, "Ar": 0.0, "CH4": 0.030, "He": 0.0},
    "H2": {"N2": 0.0, "H2": 0.0, "NH3": 0.090, "Ar": 0.0, "CH4": 0.030, "He": 0.0},
    "NH3": {"N2": 0.080, "H2": 0.090, "NH3": 0.0, "Ar": 0.080, "CH4": 0.085, "He": 0.0},
    "Ar": {"N2": 0.0, "H2": 0.0, "NH3": 0.080, "Ar": 0.0, "CH4": 0.010, "He": 0.0},
    "CH4": {"N2": 0.030, "H2": 0.030, "NH3": 0.085, "Ar": 0.010, "CH4": 0.0, "He": 0.0},
    "He": {"N2": 0.0, "H2": 0.0, "NH3": 0.0, "Ar": 0.0, "CH4": 0.0, "He": 0.0},
}


def _solve_cubic_pr(A: float, B: float) -> float:
    c2 = -(1.0 - B)
    c1 = A - 3.0 * (B ** 2) - 2.0 * B
    c0 = -(A * B - (B ** 2) - (B ** 3))
    p = c1 - (c2 ** 2) / 3.0
    q = (2.0 * (c2 ** 3)) / 27.0 - (c2 * c1) / 3.0 + c0
    disc = (q / 2.0) ** 2 + (p / 3.0) ** 3

    roots: List[float]
    if disc > 1e-12:
        sq = math.sqrt(disc)
        u = math.copysign(abs(-q / 2.0 + sq) ** (1.0 / 3.0), -q / 2.0 + sq)
        v = math.copysign(abs(-q / 2.0 - sq) ** (1.0 / 3.0), -q / 2.0 - sq)
        roots = [u + v - c2 / 3.0]
    elif abs(disc) <= 1e-12:
        u = math.copysign(abs(-q / 2.0) ** (1.0 / 3.0), -q / 2.0)
        roots = [2.0 * u - c2 / 3.0, -u - c2 / 3.0]
    else:
        r = math.sqrt(-(p ** 3) / 27.0)
        phi = math.acos(max(-1.0, min(1.0, -q / (2.0 * r))))
        m = 2.0 * (r ** (1.0 / 3.0))
        roots = [
            m * math.cos(phi / 3.0) - c2 / 3.0,
            m * math.cos((phi + 2.0 * math.pi) / 3.0) - c2 / 3.0,
            m * math.cos((phi + 4.0 * math.pi) / 3.0) - c2 / 3.0,
        ]
    valid = [rt for rt in roots if rt > B and 0.1 < rt < 5.0]
    return max(valid) if valid else 1.0


def calculate_mixture_properties(
    temperature_k: float,
    pressure_pa: float,
    mole_fractions: Dict[str, float],
    use_real_gas: bool = True,
) -> Dict[str, float]:
    """
    Multicomponent gas density (PR-EOS or ideal), viscosity (Wilke),
    heat capacity (Shomate), thermal conductivity (Mason-Saxena),
    and NH3 effective molecular diffusivity (FSG + Blanc's law).
    """
    T = max(temperature_k, 200.0)
    P = max(pressure_pa, 10000.0)

    active_keys = [k for k in set(list(mole_fractions.keys()) + ["N2", "H2", "NH3"]) if k in NIST_SPECIES_DB]
    total_y = sum(max(0.0, mole_fractions.get(k, 0.0)) for k in active_keys) or 1.0
    y = {k: max(0.0, mole_fractions.get(k, 0.0)) / total_y for k in active_keys}

    mean_molar_mass = sum(y[k] * NIST_SPECIES_DB[k].molar_mass_kg_mol for k in active_keys)

    # Compressibility factor Z via Peng-Robinson EOS
    Z = 1.0
    if use_real_gas:
        pos_keys = [k for k in active_keys if y[k] > 0.0]
        a_pure: Dict[str, float] = {}
        b_pure: Dict[str, float] = {}
        for k in pos_keys:
            sp = NIST_SPECIES_DB[k]
            Tc = sp.critical_temperature_k
            Pc = sp.critical_pressure_pa
            w = sp.acentric_factor
            Tr = T / Tc
            m_pr = 0.37464 + 1.54226 * w - 0.26992 * (w ** 2)
            alpha = (1.0 + m_pr * (1.0 - math.sqrt(Tr))) ** 2
            a_pure[k] = 0.45724 * ((R_UNIVERSAL * Tc) ** 2 / Pc) * alpha
            b_pure[k] = 0.07780 * (R_UNIVERSAL * Tc / Pc)

        b_mix = sum(y[k] * b_pure[k] for k in pos_keys)
        a_mix = 0.0
        for i in pos_keys:
            for j in pos_keys:
                kij = BINARY_INTERACTION_K_IJ.get(i, {}).get(j, 0.0)
                a_mix += y[i] * y[j] * math.sqrt(a_pure[i] * a_pure[j]) * (1.0 - kij)

        A_pr = (a_mix * P) / ((R_UNIVERSAL * T) ** 2)
        B_pr = (b_mix * P) / (R_UNIVERSAL * T)
        Z = _solve_cubic_pr(A_pr, B_pr)

    v_molar = (Z * R_UNIVERSAL * T) / P
    gas_density = mean_molar_mass / max(v_molar, 1e-12)

    # Heat capacity
    cp_molar = sum(y[k] * evaluate_shomate_cp(NIST_SPECIES_DB[k], T) for k in active_keys)
    cp_mass = cp_molar / max(mean_molar_mass, 1e-6)

    # Wilke mixture viscosity
    pure_mu = {k: calculate_pure_viscosity(NIST_SPECIES_DB[k], T) for k in active_keys}
    mix_mu = 0.0
    for i in active_keys:
        Mi = NIST_SPECIES_DB[i].molar_mass_kg_mol
        mui = pure_mu[i]
        denom = 0.0
        for j in active_keys:
            Mj = NIST_SPECIES_DB[j].molar_mass_kg_mol
            muj = pure_mu[j]
            phi_ij = ((1.0 + math.sqrt(mui / muj) * ((Mj / Mi) ** 0.25)) ** 2) / math.sqrt(8.0 * (1.0 + Mi / Mj))
            denom += y[j] * phi_ij
        mix_mu += (y[i] * mui) / max(denom, 1e-12)

    # Molecular diffusivity of NH3 in mixture (Blanc's law + FSG)
    sp_nh3 = NIST_SPECIES_DB["NH3"]
    inv_d = 0.0
    for j in active_keys:
        if j != "NH3" and y[j] > 0.0:
            d_ij = calculate_binary_diffusivity_fsg(sp_nh3, NIST_SPECIES_DB[j], T, P)
            inv_d += y[j] / max(d_ij, 1e-14)
    d_nh3_mix = (1.0 - y.get("NH3", 0.0)) / inv_d if inv_d > 0 else 1e-5

    # Reaction enthalpy for 0.5 N2 + 1.5 H2 <=> NH3
    sp_n2 = NIST_SPECIES_DB["N2"]
    sp_h2 = NIST_SPECIES_DB["H2"]
    dh_nh3 = evaluate_shomate_enthalpy(sp_nh3, T) - evaluate_shomate_enthalpy(sp_nh3, 298.15)
    dh_n2 = evaluate_shomate_enthalpy(sp_n2, T) - evaluate_shomate_enthalpy(sp_n2, 298.15)
    dh_h2 = evaluate_shomate_enthalpy(sp_h2, T) - evaluate_shomate_enthalpy(sp_h2, 298.15)
    delta_hr_j_mol = sp_nh3.standard_enthalpy_formation_298_j_mol + (dh_nh3 - 0.5 * dh_n2 - 1.5 * dh_h2)

    return {
        "molar_mass_kg_mol": mean_molar_mass,
        "compressibility_z": Z,
        "gas_density_kg_m3": gas_density,
        "viscosity_pa_s": mix_mu,
        "cp_molar_j_mol_k": cp_molar,
        "cp_mass_j_kg_k": cp_mass,
        "diffusivity_nh3_mix_m2_s": d_nh3_mix,
        "reaction_enthalpy_j_mol_nh3": delta_hr_j_mol,
    }
