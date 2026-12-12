import { describe, it, expect } from 'vitest';
import { PRESET_SCENARIOS } from './presets';
import { solveAxialProfiles } from './axialSolver';
import { runEurokinSimulation } from './eurokinEngine';
import {
  buildDefaultNH3SystemConfig,
  checkThermodynamicConsistency,
} from './nh3SystemConfig';

describe('NH3 Modular Schema, Transport Toggles & Mass Conservation Audit', () => {
  const baseInputs = PRESET_SCENARIOS[0].inputs;

  it('conserves total mass flow sum(F_i * MW_i) within 1e-6% with dynamic dP and eta', () => {
    const profile = solveAxialProfiles(
      {
        ...baseInputs,
        temperature: 700.0,
        totalPressure: 150e5,
        feedFlow: 5.0e-5,
        bedHeight: 0.12,
        particleDiameter: 0.0015,
        diffusivityMode: 'BOSANQUET_AUTO',
        enablePoreDiffusion: true,
        enablePressureDrop: true,
      },
      60
    );

    const inletMass = profile[0].totalMassFlowKgS!;
    expect(inletMass).toBeGreaterThan(0);
    for (const pt of profile) {
      const relErrPct = (Math.abs(pt.totalMassFlowKgS! - inletMass) / inletMass) * 100.0;
      expect(relErrPct).toBeLessThan(1e-6);
    }
  });

  it('drives eta -> 1.0 as dp decreases and enforces constant P(z) = P0 when enablePressureDrop is false', () => {
    const largeDp = solveAxialProfiles(
      {
        ...baseInputs,
        temperature: 723.15,
        totalPressure: 150e5,
        feedFlow: 2.0e-4,
        bedHeight: 0.08,
        particleDiameter: 0.003,
        diffusivityMode: 'BOSANQUET_AUTO',
        enablePoreDiffusion: true,
        enablePressureDrop: true,
      },
      40
    );

    const smallDp = solveAxialProfiles(
      {
        ...baseInputs,
        temperature: 723.15,
        totalPressure: 150e5,
        feedFlow: 2.0e-4,
        bedHeight: 0.08,
        particleDiameter: 0.0001,
        diffusivityMode: 'BOSANQUET_AUTO',
        enablePoreDiffusion: true,
        enablePressureDrop: true,
      },
      40
    );

    const zeroDp = solveAxialProfiles(
      {
        ...baseInputs,
        particleDiameter: 0.0,
        enablePoreDiffusion: true,
        enablePressureDrop: false,
      },
      20
    );

    const isobaricNoDiffusion = solveAxialProfiles(
      {
        ...baseInputs,
        particleDiameter: 0.003,
        enablePoreDiffusion: false,
        enablePressureDrop: false,
      },
      40
    );

    expect(smallDp[0].effectiveness).toBeGreaterThan(largeDp[0].effectiveness);
    expect(smallDp[0].effectiveness).toBeGreaterThan(0.99);
    expect(smallDp[smallDp.length - 1].deltaP).toBeGreaterThan(largeDp[largeDp.length - 1].deltaP);

    expect(zeroDp[0].effectiveness).toBe(1.0);
    for (const pt of isobaricNoDiffusion) {
      expect(pt.pressure).toBe(baseInputs.totalPressure);
      expect(pt.deltaP).toBe(0);
      expect(pt.effectiveness).toBe(1.0);
    }
  });

  it('detects thermodynamic consistency violations on inconsistent proprietary overrides', () => {
    const defaultCfg = buildDefaultNH3SystemConfig();
    // Verify matched (kf, kr) pair passes consistency check within tolerance
    const tRef = 673.15;
    const eqAtRef = checkThermodynamicConsistency(defaultCfg, tRef);
    const matchedKr = eqAtRef.kfValue / Math.pow(eqAtRef.keqThermodynamic, 2);
    const matchedCfg = buildDefaultNH3SystemConfig({
      reverseRate: {
        ...defaultCfg.reverseRate,
        preExponentialA: matchedKr,
        activationEnergy: 0.0,
        referenceSource: 'Thermodynamically matched at 673.15 K',
      },
    });
    const okChk = checkThermodynamicConsistency(matchedCfg, tRef);
    expect(okChk.isConsistent).toBe(true);
    expect(okChk.severity).toBe('OK');

    const badSim = runEurokinSimulation({
      ...baseInputs,
      proprietaryKineticOverrides: {
        forwardRate: {
          name: 'Proprietary Overridden kf',
          direction: 'forward',
          preExponentialA: 1.0e8,
          preExponentialUnits: 'kmol/(m^3_bed*h*atm^1.5)',
          activationEnergy: 87090,
          activationEnergyUnits: 'J/mol',
          referenceSource: 'Synthetic test fixture',
          isProprietaryPlaceholder: true,
        },
      },
    });

    expect(badSim.thermodynamicConsistency).toBeDefined();
    expect(badSim.thermodynamicConsistency!.isConsistent).toBe(false);
    expect(['WARNING', 'CRITICAL']).toContain(badSim.thermodynamicConsistency!.severity);
  });
});
