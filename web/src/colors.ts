// Node colours by primary label. Muted, distinguishable palette grouped by domain:
// spatial (slate/stone), HVAC equipment (blues/teals), events (warm), knowledge (violet), orgs (greens).
export const LABEL_COLORS: Record<string, string> = {
  Site: '#334155',
  Level: '#64748b',
  Zone: '#94a3b8',
  Space: '#a8a29e',
  AHU: '#1d4ed8',
  VAV: '#3b82f6',
  Fan: '#0891b2',
  Coil: '#0d9488',
  Damper: '#14b8a6',
  Filter: '#5eead4',
  Sensor: '#06b6d4',
  Equipment: '#2563eb',
  Point: '#7dd3fc',
  Incident: '#dc2626',
  WorkOrder: '#d97706',
  Alarm: '#f97316',
  SOP: '#7c3aed',
  SOPStep: '#a78bfa',
  FailureMode: '#be123c',
  Symptom: '#f43f5e',
  Vendor: '#15803d',
  Team: '#65a30d',
  Document: '#78716c',
  Chunk: '#d6d3d1',
}

export const FALLBACK_COLOR = '#9ca3af'

export const colorFor = (label: string) => LABEL_COLORS[label] ?? FALLBACK_COLOR

export const EVENT_LABELS = new Set(['Incident', 'WorkOrder', 'Alarm'])
