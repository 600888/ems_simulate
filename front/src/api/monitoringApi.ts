import { instance } from "./http";

export type MonitorStatus =
  | "normal"
  | "pending"
  | "stale"
  | "bad_quality"
  | "offline"
  | "missing"
  | "unavailable";
export type MonitorKind = "analog" | "digital";

export interface PointReference {
  channel_id: number;
  source: "yc" | "yx" | "opcua";
  point_id: number;
}

interface PointDisplay {
  name: string;
  code: string;
  kind: MonitorKind | null;
  unit: string | null;
  station?: number;
  device_name: string;
}

export interface MonitorCandidate extends PointReference, PointDisplay {
  already_added: boolean;
}

export interface MonitorEntry extends PointDisplay {
  id: number;
  channel_id: number | null;
  pinned: boolean;
  available: boolean;
}

export interface MonitorSnapshot extends MonitorEntry {
  status: MonitorStatus;
  value: number | string | boolean | null;
  quality: string | number | null;
  sampled_at: string | null;
}

interface AddResult {
  added: number[];
  already_added: number[];
  issues: (PointReference & { reason: "missing" | "unsupported" })[];
}

export function pointReferenceKey(point: PointReference): string {
  return `${point.channel_id}/${point.source}/${point.point_id}`;
}

const base = "/api/monitoring";

export async function getMonitoringEntries(
  signal?: AbortSignal,
): Promise<MonitorEntry[]> {
  const { data } = await instance.get(`${base}/entries`, {
    signal,
    silentErrors: true,
  });
  return data.data;
}

export async function getMonitoringCandidates(
  channelId: number,
  params: { search: string; kind?: MonitorKind; offset: number; limit: number },
  signal?: AbortSignal,
): Promise<{ items: MonitorCandidate[]; total: number; supported: boolean }> {
  const { data } = await instance.get(
    `${base}/channels/${channelId}/candidates`,
    { params, signal, silentErrors: true },
  );
  return data.data;
}

export async function addMonitoringEntries(
  points: MonitorCandidate[],
): Promise<AddResult> {
  const references = points.map(({ channel_id, source, point_id }) => ({
    channel_id,
    source,
    point_id,
  }));
  const { data } = await instance.post(
    `${base}/entries/batch`,
    { points: references },
    { silentErrors: true },
  );
  return data.data;
}

export async function setMonitoringPin(
  id: number,
  pinned: boolean,
): Promise<void> {
  await instance.patch(
    `${base}/entries/${id}`,
    { pinned },
    { silentErrors: true },
  );
}

export async function removeMonitoringEntry(id: number): Promise<void> {
  await instance.delete(`${base}/entries/${id}`, { silentErrors: true });
}

export async function getMonitoringSnapshots(
  ids: number[],
  signal: AbortSignal,
): Promise<{ observed_at: string; items: MonitorSnapshot[] }> {
  const { data } = await instance.post(
    `${base}/snapshots`,
    { ids },
    { signal, silentErrors: true },
  );
  return data.data;
}
