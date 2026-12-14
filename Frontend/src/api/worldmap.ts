import { http } from '../utils/http'

export type WaypointVisibility = 'public' | 'personal' | 'shared'
export type TileTriggerReason = 'scheduled' | 'manual' | 'client_sync' | 'rollback'
export type TileStorageKind = 'full' | 'reverse_delta'
export type RenderEngine = 'auto' | 'rust' | 'python'

export interface WorldMapSettings {
  sync_enabled: boolean
  auto_render_enabled: boolean
  refresh_interval_seconds: number
  max_chunks_per_sync: number
  enable_pixel_delta: boolean
  version_retention_count: number
  version_retention_days: number
  gc_interval_hours: number
  render_engine?: RenderEngine
  rust_renderer_available?: boolean
}

export interface WorldMapSettingsUpdate {
  sync_enabled?: boolean
  auto_render_enabled?: boolean
  refresh_interval_seconds?: number
  max_chunks_per_sync?: number
  enable_pixel_delta?: boolean
  version_retention_count?: number
  version_retention_days?: number
  gc_interval_hours?: number
  render_engine?: RenderEngine
}

export interface WorldMapStorageStats {
  total_versions: number
  full_versions: number
  delta_versions: number
  total_bytes: number
}

export interface WorldMapGcResponse {
  versions_pruned: number
  files_deleted: number
  bytes_freed: number
  tmp_files_cleaned: number
}

export interface RenderRunBrief {
  id: number
  trigger_reason: 'scheduled' | 'manual'
  status: 'running' | 'completed' | 'failed'
  triggered_by_name: string | null
  chunks_processed: number
  tiles_updated: number
  new_versions_created: number
  error_message: string | null
  started_at: string
  finished_at: string | null
}

export interface DimensionSummary {
  dimension_key: string
  display_name: string
  head_revision: number
  lit_chunk_count: number
  tile_count_z0: number
  min_cx: number | null
  max_cx: number | null
  min_cz: number | null
  max_cz: number | null
  updated_at: string
}

export type SchedulerState = 'running' | 'paused_no_players' | 'disabled'

export interface WorldsOverview {
  dimensions: DimensionSummary[]
  world_source_configured: boolean
  map_data_configured: boolean
  settings: WorldMapSettings
  last_render_run: RenderRunBrief | null
  next_scheduled_at: string | null
  scheduler_state?: SchedulerState
  online_players?: number | null
}

export interface TileEntry {
  z: number
  tx: number
  ty: number
  file_path: string
  content_hash: string
  version_no: number
  revision: number
  lit_chunk_count: number
  last_contributor_account_id: number | null
  last_contributor_name: string | null
  updated_at: string
}

export interface TileListResponse {
  dimension_key: string
  z: number
  head_revision: number
  tiles: TileEntry[]
}

export interface ChunkAttribution {
  cx: number
  cz: number
  tx: number
  ty: number
  contributor_account_id: number | null
  contributor_name: string | null
  first_contributor_name: string | null
  first_lit_at: string
  last_contributed_at: string
  last_rendered_at: string | null
  dirty: boolean
  revision: number
  tile_version: number | null
  tile_file_path: string | null
}

export interface TileVersionEntry {
  id: number
  dimension_key: string
  z: number
  tx: number
  ty: number
  version_no: number
  revision: number
  file_path: string
  content_hash: string
  storage_kind: TileStorageKind
  changed_pixels: number | null
  file_size_bytes: number | null
  lit_chunk_count: number
  contributor_account_id: number | null
  contributor_name: string | null
  trigger_reason: TileTriggerReason
  source_timestamp: string
  note: string | null
  created_at: string
  is_current: boolean
}

export interface WaypointItem {
  id: string
  dimension_key: string
  owner_account_id: number
  owner_name: string
  visibility: WaypointVisibility
  name: string
  x: number
  y: number
  z: number
  color: string
  icon: string
  description: string | null
  content_hash: string
  revision: number
  is_mine: boolean
  can_edit: boolean
  is_subscribed: boolean
  deleted_at: string | null
  created_at: string
  updated_at: string
}

export interface WaypointCreatePayload {
  id?: string
  dimension_key: string
  visibility: WaypointVisibility
  name: string
  x: number
  y?: number
  z: number
  color: string
  icon?: string
  description?: string | null
}

export interface WaypointUpdatePayload {
  visibility?: WaypointVisibility
  name?: string
  x?: number
  y?: number | null
  z?: number
  color?: string
  icon?: string
  description?: string | null
}

export interface RenderSettingsResponse {
  settings: WorldMapSettings
  recent_runs: RenderRunBrief[]
  next_scheduled_at: string | null
  scheduler_state?: SchedulerState
  online_players?: number | null
  world_source_configured: boolean
  map_data_configured: boolean
  storage_stats: WorldMapStorageStats
}

export async function getWorldsOverview(): Promise<WorldsOverview> {
  const { data } = await http.get<WorldsOverview>('/v1/map/worlds')
  return data
}

export async function listWorldTiles(dimKey: string, z: number): Promise<TileListResponse> {
  const { data } = await http.get<TileListResponse>(
    `/v1/map/worlds/${encodeURIComponent(dimKey)}/tiles`,
    { params: { z } },
  )
  return data
}

const TILE_CACHE_NAME = 'pch-worldmap-tiles-v1'
const MAX_PERSISTENT_TILES = 2000
const PERSISTENT_EVICT_BATCH = 200

function buildTileCacheUrl(
  dimKey: string,
  z: number,
  tx: number,
  ty: number,
  versionNo?: number,
  contentHash?: string,
): string | null {
  if (!contentHash && versionNo === undefined) return null
  const q = new URLSearchParams()
  if (versionNo !== undefined) q.set('version', String(versionNo))
  if (contentHash) q.set('h', contentHash)
  const origin = typeof window !== 'undefined' && window.location?.origin ? window.location.origin : 'https://pch.local'
  return `${origin}/api/v1/map/worlds/${encodeURIComponent(dimKey)}/tiles/${z}/${tx}/${ty}.png?${q.toString()}`
}

async function openTileCache(): Promise<Cache | null> {
  try {
    if (typeof caches === 'undefined') return null
    return await caches.open(TILE_CACHE_NAME)
  } catch {
    return null
  }
}

export async function evictTileCache(
  dimKey: string,
  z: number,
  tx: number,
  ty: number,
  versionNo?: number,
  contentHash?: string,
): Promise<void> {
  const cacheUrl = buildTileCacheUrl(dimKey, z, tx, ty, versionNo, contentHash)
  if (!cacheUrl) return
  const tileCache = await openTileCache()
  if (!tileCache) return
  try {
    await tileCache.delete(cacheUrl)
  } catch {
    // 忽略清理异常
  }
}

async function trimTileCacheIfNeeded(tileCache: Cache, currentUrl: string): Promise<void> {
  if (typeof tileCache.keys !== 'function') return
  try {
    const keys = await tileCache.keys()
    const pathPrefix = currentUrl.split('?')[0]
    // 1. 清理同坐标旧哈希缓存条目
    for (const req of keys) {
      const reqUrl = typeof req === 'string' ? req : req.url
      if (reqUrl !== currentUrl && reqUrl.startsWith(`${pathPrefix}?h=`)) {
        await tileCache.delete(req)
      }
    }
    // 2. 总量超上限时淘汰最早一批，防 QuotaExceededError
    if (keys.length > MAX_PERSISTENT_TILES) {
      const toEvict = keys.slice(0, Math.min(PERSISTENT_EVICT_BATCH, keys.length - MAX_PERSISTENT_TILES + PERSISTENT_EVICT_BATCH))
      for (const req of toEvict) {
        const reqUrl = typeof req === 'string' ? req : req.url
        if (reqUrl !== currentUrl) {
          await tileCache.delete(req)
        }
      }
    }
  } catch {
    // 忽略维护异常
  }
}

function isCacheableTileResponse(
  blob: Blob,
  headers: Record<string, unknown> | undefined,
  contentHash?: string,
): boolean {
  if (!blob || blob.size <= 0) return false
  if (blob.type && !blob.type.startsWith('image/')) return false
  if (contentHash && headers) {
    const etag = String(headers.etag ?? headers.ETag ?? '')
    const cc = String(headers['cache-control'] ?? headers['Cache-Control'] ?? '').toLowerCase()
    if (etag && !etag.includes(contentHash) && !cc.includes('immutable')) {
      return false
    }
  }
  return true
}

export async function fetchTileBlob(
  dimKey: string,
  z: number,
  tx: number,
  ty: number,
  versionNo?: number,
  contentHash?: string,
): Promise<Blob> {
  const cacheUrl = buildTileCacheUrl(dimKey, z, tx, ty, versionNo, contentHash)
  const tileCache = cacheUrl ? await openTileCache() : null
  if (tileCache && cacheUrl) {
    try {
      const hit = await tileCache.match(cacheUrl)
      if (hit) {
        const cachedBlob = await hit.blob()
        if (cachedBlob.size > 0 && (!cachedBlob.type || cachedBlob.type.startsWith('image/'))) {
          return cachedBlob
        }
        await tileCache.delete(cacheUrl)
      }
    } catch {
      // 忽略本地 Cache Storage 读取异常，回退网络拉取
    }
  }

  const params: Record<string, string | number> = {}
  if (versionNo !== undefined) params.version = versionNo
  if (contentHash) params.h = contentHash
  const resp = await http.get<Blob>(
    `/v1/map/worlds/${encodeURIComponent(dimKey)}/tiles/${z}/${tx}/${ty}.png`,
    {
      params: Object.keys(params).length > 0 ? params : undefined,
      headers: { Accept: 'image/webp,image/png,*/*' },
      responseType: 'blob',
    },
  )
  const { data, headers } = resp

  if (
    tileCache &&
    cacheUrl &&
    typeof Response !== 'undefined' &&
    isCacheableTileResponse(data, headers as Record<string, unknown> | undefined, contentHash)
  ) {
    void (async () => {
      try {
        await tileCache.put(
          cacheUrl,
          new Response(data, {
            headers: { 'Content-Type': data.type || 'image/webp' },
          }),
        )
        await trimTileCacheIfNeeded(tileCache, cacheUrl)
      } catch {
        // 配额满时清理旧条目后忽略
        await trimTileCacheIfNeeded(tileCache, cacheUrl)
      }
    })()
  }
  return data
}

export async function getChunksMeta(
  dimKey: string,
  bounds: { min_cx: number; max_cx: number; min_cz: number; max_cz: number },
): Promise<ChunkAttribution[]> {
  const { data } = await http.get<{ dimension_key: string; chunks: ChunkAttribution[] }>(
    `/v1/map/worlds/${encodeURIComponent(dimKey)}/chunks/meta`,
    { params: bounds },
  )
  return data.chunks
}

export async function listTileVersions(
  dimKey: string,
  opts?: { z?: number; tx?: number; ty?: number; limit?: number },
): Promise<TileVersionEntry[]> {
  const { data } = await http.get<{ dimension_key: string; versions: TileVersionEntry[] }>(
    `/v1/map/worlds/${encodeURIComponent(dimKey)}/versions`,
    { params: opts },
  )
  return data.versions
}

export async function rollbackTileVersion(
  dimKey: string,
  z: number,
  tx: number,
  ty: number,
  targetVersionNo: number,
  note?: string,
): Promise<{ new_version_no: number; rolled_back_to_version_no: number }> {
  const { data } = await http.post<{
    new_version_no: number
    rolled_back_to_version_no: number
  }>(`/v1/map/worlds/${encodeURIComponent(dimKey)}/tiles/${z}/${tx}/${ty}/rollback`, {
    target_version_no: targetVersionNo,
    note: note || null,
  })
  return data
}

export async function listWaypoints(opts: {
  dimension_key?: string
  visibility?: 'all' | WaypointVisibility
  q?: string
}): Promise<WaypointItem[]> {
  const { data } = await http.get<{ waypoints: WaypointItem[] }>('/v1/map/waypoints', {
    params: opts,
  })
  return data.waypoints
}

export async function createWaypoint(payload: WaypointCreatePayload): Promise<WaypointItem> {
  const { data } = await http.post<WaypointItem>('/v1/map/waypoints', payload)
  return data
}

export async function updateWaypoint(
  id: string,
  payload: WaypointUpdatePayload,
  contentHash: string,
): Promise<WaypointItem> {
  const { data } = await http.patch<WaypointItem>(`/v1/map/waypoints/${id}`, payload, {
    headers: { 'If-Match': `"${contentHash}"` },
  })
  return data
}

export async function deleteWaypoint(id: string, contentHash: string): Promise<void> {
  await http.delete(`/v1/map/waypoints/${id}`, { headers: { 'If-Match': `"${contentHash}"` } })
}

export async function updateWaypointSubscription(id: string, subscribed: boolean): Promise<WaypointItem> {
  const { data } = await http.put<WaypointItem>(`/v1/map/waypoints/${id}/subscription`, { subscribed })
  return data
}

export async function getMapSettings(): Promise<RenderSettingsResponse> {
  const { data } = await http.get<RenderSettingsResponse>('/v1/map/settings')
  return data
}

export async function updateMapSettings(
  payload: WorldMapSettingsUpdate,
): Promise<WorldMapSettings> {
  const { data } = await http.patch<WorldMapSettings>('/v1/map/settings', payload)
  return data
}

export interface RenderProgress {
  running: boolean
  phase: 'idle' | 'scanning' | 'rendering' | 'pyramid' | 'completed' | 'failed'
  current_dimension: string | null
  total_tiles: number
  done_tiles: number
  chunks_processed: number
  tiles_updated: number
  new_versions_created: number
  started_at: string | null
  finished_at: string | null
  error_message: string | null
}

export async function triggerRenderNow(payload?: {
  dimension_key?: string
  force?: boolean
  discover_from_world?: boolean
  background?: boolean
}): Promise<RenderRunBrief> {
  const { data } = await http.post<RenderRunBrief>('/v1/map/admin/render-now', payload ?? {})
  return data
}

export async function getRenderProgress(): Promise<RenderProgress> {
  const { data } = await http.get<RenderProgress>('/v1/map/admin/render-progress')
  return data
}

export async function triggerGcNow(): Promise<WorldMapGcResponse> {
  const { data } = await http.post<WorldMapGcResponse>('/v1/map/admin/gc-now')
  return data
}
