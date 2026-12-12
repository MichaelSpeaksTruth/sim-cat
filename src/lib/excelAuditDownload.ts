import { SimulationResult } from '../types/eurokin';

export function formatAuditTimestampFilename(date = new Date()): string {
  const pad = (n: number) => String(n).padStart(2, '0');
  const yyyy = date.getFullYear();
  const mm = pad(date.getMonth() + 1);
  const dd = pad(date.getDate());
  const hh = pad(date.getHours());
  const min = pad(date.getMinutes());
  return `SimCat_NH3_Audit_${yyyy}${mm}${dd}_${hh}${min}.xlsx`;
}

export async function downloadSupervisedAuditExcel(simulation: SimulationResult): Promise<string> {
  const filename = formatAuditTimestampFilename();
  const response = await fetch('/api/audit/excel', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      inputs: simulation.inputs,
      axialProfiles: simulation.axialProfiles,
      overallStatus: simulation.overallStatus,
    }),
  });

  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try {
      const errJson = await response.json();
      if (errJson?.error) detail = errJson.error;
    } catch {
      // ignore non-JSON error body
    }
    throw new Error(`Failed to generate Excel audit workbook (${detail}). Ensure Sim-Cat Python backend is running.`);
  }

  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
  return filename;
}
