import { instance } from "./http";
import type { TrendPoint } from "@/utils/opcuaTrendPlot";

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
  source: "yc" | "yx" | "opcua" | "dlt698" | "iec61850";
  point_id: number | string;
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

interface MappingPoint {
  device_name: string;
  point_code: string;
}

export interface MonitoringDetails {
  write_type: string | null;
  write_error: string | null;
  mappings: {
    id: number;
    target: MappingPoint;
    sources: (MappingPoint & { alias: string })[];
    formula: string;
    enabled: boolean;
    is_source: boolean;
    is_target: boolean;
  }[];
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

export async function getMonitoringDetails(
  id: number,
  signal: AbortSignal,
): Promise<MonitoringDetails> {
  const { data } = await instance.get(`${base}/entries/${id}/details`, {
    signal,
    silentErrors: true,
  });
  return data.data;
}

export async function setMonitoringValue(
  id: number,
  value: string | boolean,
): Promise<void> {
  await instance.put(
    `${base}/entries/${id}/value`,
    { value },
    { silentErrors: true },
  );
}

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
  points: (PointReference & { pinned?: boolean })[],
): Promise<AddResult> {
  const references = points.map(({ channel_id, source, point_id, pinned }) => ({
    channel_id,
    source,
    point_id,
    pinned,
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

export async function clearMonitoringEntries(): Promise<number> {
  const { data } = await instance.delete(`${base}/entries`, {
    silentErrors: true,
  });
  return data.data.deleted_count;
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

export async function getMonitoringTrends(
  cursor: string | undefined,
  signal: AbortSignal,
): Promise<{
  cursor: string;
  reset: boolean;
  cutoff: string;
  series: Record<number, TrendPoint[]>;
}> {
  const { data } = await instance.get(`${base}/trends`, {
    params: { cursor },
    signal,
    silentErrors: true,
  });
  return data.data;
}
