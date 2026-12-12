/**
 * Centralized Chemical & Kinetic Parameter Schema (TypeScript)
 * Mirrors nh3_system_config.py for modular Ammonia (N2 + 3 H2 <=> 2 NH3)
 * and extensible future reaction systems.
 */

import { NIST_SPECIES_REGISTRY } from './nist/speciesRegistry';
import { evaluateShomateEnthalpy, evaluateShomateEntropy } from './nist/propertyCorrelationEngine';

export const R_UNIVERSAL = 8.314462618; // J/(mol·K)
export const P_STANDARD_ATM_PA = 101325.0;
export const P_STANDARD_BAR_PA = 100000.0;

export type BasisTag = 'bar^-1' | 'Pa^-1' | 'atm^-1' | 'm^3/mol';
export type EnergyUnit = 'J/mol' | 'kJ/mol' | 'cal/mol';
export type ReactionMode = 'reversible' | 'synthesis' | 'decomposition';
export type EquilibriumMethod = 'NIST_SHOMATE_GIBBS' | 'DYSON_EMPIRICAL_KP';
export type KineticModelForm = 'DYSON_TEMKIN_PYZHEV' | 'LHHW_ADSORPTION_COUPLED';
export type DiffusivityMode = 'USER_SUPPLIED' | 'BOSANQUET_AUTO';

export interface RateConstantSpec {
  name: string;
  direction: 'forward' | 'reverse';
  preExponentialA: number;
  preExponentialUnits: string;
  activationEnergy: number;
  activationEnergyUnits: EnergyUnit;
  temperatureExponentBeta?: number;
  referenceSource?: string;
  isProprietaryPlaceholder: boolean;
  notes?: string;
}

export interface AdsorptionConstantSpec {
  speciesId: string;
  K0: number;
  deltaHAds: number;
  enthalpyUnits: EnergyUnit;
  basis: BasisTag;
  exponent: number;
  referenceSource?: string;
  isProprietaryPlaceholder: boolean;
  notes?: string;
}

export interface EquilibriumConstantSpec {
  reactionEquation: string;
  method: EquilibriumMethod;
  standardPressurePa: number;
  basis: string;
  stoichiometricPowerToKfKr: number;
  useFugacityCorrection: boolean;
  referenceSource: string;
}

export interface ThermodynamicConsistencyCheck {
  temperatureK: number;
  keqThermodynamic: number;
  kfValue: number;
  krValue: number;
  kineticRatioToPower: number;
  stoichiometricPower: number;
  relativeError: number;
  tolerance: number;
  isConsistent: boolean;
  severity: 'OK' | 'WARNING' | 'CRITICAL';
  message: string;
}

export interface ProprietaryKineticOverrides {
  forwardRate?: RateConstantSpec;
  reverseRate?: RateConstantSpec;
  adsorptionConstants?: Record<string, AdsorptionConstantSpec>;
  equilibriumMethod?: EquilibriumMethod;
  kineticModelForm?: KineticModelForm;
  epsilonNH3Atm?: number;
}

export interface CatalyticReactionSystemConfig {
  systemId: string;
  systemName: string;
  reactionEquation: string;
  stoichiometry: Record<string, number>;
  speciesIds: string[];
  forwardRate: RateConstantSpec;
  reverseRate: RateConstantSpec;
  adsorptionConstants: Record<string, AdsorptionConstantSpec>;
  equilibriumSpec: EquilibriumConstantSpec;
  kineticModelForm: KineticModelForm;
  epsilonNH3Atm: number;
}

function toJMol(val: number, unit: EnergyUnit): number {
  if (unit === 'J/mol') return val;
  if (unit === 'kJ/mol') return val * 1000.0;
  return val * 4.184;
}

export function evaluateArrheniusRateConstant(spec: RateConstantSpec, temperatureK: number): number {
  const T = Math.max(temperatureK, 200.0);
  const eaJ = toJMol(spec.activationEnergy, spec.activationEnergyUnits);
  const beta = spec.temperatureExponentBeta ?? 0.0;
  const tTerm = beta !== 0.0 ? Math.pow(T, beta) : 1.0;
  return spec.preExponentialA * tTerm * Math.exp(-eaJ / (R_UNIVERSAL * T));
}

export function evaluateAdsorptionConstant(spec: AdsorptionConstantSpec, temperatureK: number): number {
  const T = Math.max(temperatureK, 200.0);
  const dhJ = toJMol(spec.deltaHAds, spec.enthalpyUnits);
  return spec.K0 * Math.exp(-dhJ / (R_UNIVERSAL * T));
}

export function evaluateAdsorptionConstantAtm(spec: AdsorptionConstantSpec, temperatureK: number): number {
  const kRaw = evaluateAdsorptionConstant(spec, temperatureK);
  if (spec.basis === 'atm^-1') return kRaw;
  if (spec.basis === 'bar^-1') return kRaw * (P_STANDARD_ATM_PA / P_STANDARD_BAR_PA);
  if (spec.basis === 'Pa^-1') return kRaw * P_STANDARD_ATM_PA;
  return kRaw * (P_STANDARD_ATM_PA / (R_UNIVERSAL * Math.max(temperatureK, 1.0)));
}

export function evaluateNH3EquilibriumKp(
  temperatureK: number,
  method: EquilibriumMethod = 'DYSON_EMPIRICAL_KP'
): {
  kpActiveAtmInv: number;
  kpNistAtmInv: number;
  kpDysonAtmInv: number;
  deltaHrJMol: number;
  deltaSrJMolK: number;
  deltaGrJMol: number;
} {
  const T = Math.min(Math.max(temperatureK, 298.15), 1400.0);
  const spNH3 = NIST_SPECIES_REGISTRY.NH3;
  const spN2 = NIST_SPECIES_REGISTRY.N2;
  const spH2 = NIST_SPECIES_REGISTRY.H2;

  const dhNH3 = evaluateShomateEnthalpy(spNH3, T) - evaluateShomateEnthalpy(spNH3, 298.15);
  const dhN2 = evaluateShomateEnthalpy(spN2, T) - evaluateShomateEnthalpy(spN2, 298.15);
  const dhH2 = evaluateShomateEnthalpy(spH2, T) - evaluateShomateEnthalpy(spH2, 298.15);
  const deltaHr = spNH3.standardEnthalpyFormation298.value + (dhNH3 - 0.5 * dhN2 - 1.5 * dhH2);

  const sNH3 = evaluateShomateEntropy(spNH3, T);
  const sN2 = evaluateShomateEntropy(spN2, T);
  const sH2 = evaluateShomateEntropy(spH2, T);
  const deltaSr = sNH3 - 0.5 * sN2 - 1.5 * sH2;
  const deltaGr = deltaHr - T * deltaSr;

  const kpNist = Math.exp(-deltaGr / (R_UNIVERSAL * T));
  const log10KpDyson =
    -2.691122 * Math.log10(T) -
    5.519265e-5 * T +
    1.848863e-7 * Math.pow(T, 2) +
    2001.6 / T +
    2.6899;
  const kpDyson = Math.pow(10.0, log10KpDyson);

  return {
    kpActiveAtmInv: method === 'NIST_SHOMATE_GIBBS' ? kpNist : kpDyson,
    kpNistAtmInv: kpNist,
    kpDysonAtmInv: kpDyson,
    deltaHrJMol: deltaHr,
    deltaSrJMolK: deltaSr,
    deltaGrJMol: deltaGr,
  };
}

export function buildDefaultNH3SystemConfig(
  overrides?: ProprietaryKineticOverrides
): CatalyticReactionSystemConfig {
  const defaultKf: RateConstantSpec = {
    name: 'k_f (NH3 Synthesis Forward Rate Constant)',
    direction: 'forward',
    preExponentialA: 1.79e4,
    preExponentialUnits: 'kmol/(m^3_bed*h*atm^1.5)',
    activationEnergy: 87090.0,
    activationEnergyUnits: 'J/mol',
    temperatureExponentBeta: 0.0,
    referenceSource: 'Dyson & Baddour, Ind. Eng. Chem. Fundam. 7 (1968) 593-598',
    isProprietaryPlaceholder: false,
    notes: 'Override via proprietaryKineticOverrides without altering solver code.',
  };

  const defaultKr: RateConstantSpec = {
    name: 'k_r (NH3 Decomposition Reverse Rate Constant)',
    direction: 'reverse',
    preExponentialA: 2.57e16,
    preExponentialUnits: 'kmol*atm^0.5/(m^3_bed*h)',
    activationEnergy: 198300.0,
    activationEnergyUnits: 'J/mol',
    temperatureExponentBeta: 0.0,
    referenceSource: 'Dyson & Baddour, Ind. Eng. Chem. Fundam. 7 (1968) 593-598',
    isProprietaryPlaceholder: false,
    notes: 'Linked via (k_f / k_r)^0.5 = K_p(T) for 0.5 N2 + 1.5 H2 <=> NH3.',
  };

  const defaultAdsorption: Record<string, AdsorptionConstantSpec> = {
    NH3: {
      speciesId: 'NH3',
      K0: 1.0,
      deltaHAds: 0.0,
      enthalpyUnits: 'J/mol',
      basis: 'atm^-1',
      exponent: 1.0,
      referenceSource: 'Temkin-Pyzhev strong-NH3-inhibition / LHHW hook',
      isProprietaryPlaceholder: true,
    },
    N2: {
      speciesId: 'N2',
      K0: 1.0e-4,
      deltaHAds: -35000.0,
      enthalpyUnits: 'J/mol',
      basis: 'bar^-1',
      exponent: 0.5,
      referenceSource: 'Dissociative N2 adsorption placeholder hook',
      isProprietaryPlaceholder: true,
    },
    H2: {
      speciesId: 'H2',
      K0: 1.0e-3,
      deltaHAds: -25000.0,
      enthalpyUnits: 'J/mol',
      basis: 'bar^-1',
      exponent: 0.5,
      referenceSource: 'Dissociative H2 adsorption placeholder hook',
      isProprietaryPlaceholder: true,
    },
  };

  const eqMethod: EquilibriumMethod = overrides?.equilibriumMethod ?? 'DYSON_EMPIRICAL_KP';

  return {
    systemId: 'nh3_haber_bosch',
    systemName: 'Ammonia Synthesis & Decomposition (NH3)',
    reactionEquation: 'N2 + 3 H2 <=> 2 NH3',
    stoichiometry: { N2: -1.0, H2: -3.0, NH3: 2.0, Ar: 0.0, CH4: 0.0, He: 0.0 },
    speciesIds: ['N2', 'H2', 'NH3', 'Ar', 'CH4', 'He'],
    forwardRate: overrides?.forwardRate ?? defaultKf,
    reverseRate: overrides?.reverseRate ?? defaultKr,
    adsorptionConstants: overrides?.adsorptionConstants ?? defaultAdsorption,
    equilibriumSpec: {
      reactionEquation: '0.5 N2 + 1.5 H2 <=> NH3 (overall: N2 + 3 H2 <=> 2 NH3)',
      method: eqMethod,
      standardPressurePa: P_STANDARD_ATM_PA,
      basis: 'atm^-1',
      stoichiometricPowerToKfKr: 0.5,
      useFugacityCorrection: false,
      referenceSource: 'NIST-JANAF Shomate / Dyson & Baddour (1968)',
    },
    kineticModelForm: overrides?.kineticModelForm ?? 'DYSON_TEMKIN_PYZHEV',
    epsilonNH3Atm: overrides?.epsilonNH3Atm ?? 1e-4,
  };
}

export function checkThermodynamicConsistency(
  config: CatalyticReactionSystemConfig,
  temperatureK: number,
  tolerance = 0.15
): ThermodynamicConsistencyCheck {
  const eq = evaluateNH3EquilibriumKp(temperatureK, config.equilibriumSpec.method);
  const keq = eq.kpActiveAtmInv;
  const kf = evaluateArrheniusRateConstant(config.forwardRate, temperatureK);
  const kr = evaluateArrheniusRateConstant(config.reverseRate, temperatureK);
  const p = config.equilibriumSpec.stoichiometricPowerToKfKr;

  if (kf <= 0 || kr <= 0) {
    return {
      temperatureK,
      keqThermodynamic: keq,
      kfValue: kf,
      krValue: kr,
      kineticRatioToPower: 0,
      stoichiometricPower: p,
      relativeError: 1,
      tolerance,
      isConsistent: false,
      severity: 'CRITICAL',
      message: `Invalid non-positive rate constant at T=${temperatureK.toFixed(2)} K.`,
    };
  }

  const ratioPow = Math.pow(kf / kr, p);
  const relErr = Math.abs(ratioPow - keq) / Math.max(Math.abs(keq), 1e-30);
  const isOk = relErr <= tolerance;
  const severity: 'OK' | 'WARNING' | 'CRITICAL' = isOk
    ? 'OK'
    : relErr > Math.max(tolerance * 3.0, 0.5)
    ? 'CRITICAL'
    : 'WARNING';

  return {
    temperatureK,
    keqThermodynamic: keq,
    kfValue: kf,
    krValue: kr,
    kineticRatioToPower: ratioPow,
    stoichiometricPower: p,
    relativeError: relErr,
    tolerance,
    isConsistent: isOk,
    severity,
    message: isOk
      ? `Thermodynamically consistent at ${temperatureK.toFixed(2)} K (${(relErr * 100).toFixed(2)}% <= ${(tolerance * 100).toFixed(1)}%).`
      : `Thermodynamic consistency warning at ${temperatureK.toFixed(2)} K: (kf/kr)^${p} = ${ratioPow.toExponential(3)} vs K_eq = ${keq.toExponential(3)} (${(relErr * 100).toFixed(2)}% > ${(tolerance * 100).toFixed(1)}%).`,
  };
}
