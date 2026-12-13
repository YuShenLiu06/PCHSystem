import { describe, expect, it } from 'vitest'
import type { WaypointItem } from '../api/worldmap'
import { clusterVisibleWaypoints, computeExpandCamera } from './worldmapCluster'

function makeWp(
  id: string,
  x: number,
  z: number,
  visibility: 'public' | 'personal' | 'shared' = 'public',
): WaypointItem {
  return {
    id,
    dimension_key: 'minecraft:overworld',
    owner_account_id: 1,
    owner_name: 'Alice',
    visibility,
    name: `WP-${id}`,
    x,
    y: 64,
    z,
    color: '#4ade80',
    icon: 'pin',
    description: null,
    content_hash: 'abc',
    revision: 1,
    is_mine: true,
    can_edit: true,
    is_subscribed: false,
    deleted_at: null,
    created_at: '2026-12-13T00:00:00Z',
    updated_at: '2026-12-13T00:00:00Z',
  }
}

describe('worldmapCluster', () => {
  it('clusters nearby waypoints at close screen distance and splits them when zoomed in', () => {
    const wps = [
      makeWp('a', 0, 0, 'public'),
      makeWp('b', 18, 4, 'personal'),
      makeWp('c', 220, 0, 'shared'),
    ]

    // 缩放 2 px/格：a 与 b 仅相距 36px < 66px，合并为 1 簇；c 相距 440px 保持独立
    const mid = clusterVisibleWaypoints(wps, { centerX: 50, centerZ: 0, pxPerBlock: 2 }, 900, 600)
    expect(mid).toHaveLength(2)
    const cluster = mid.find((m) => m.kind === 'cluster')
    expect(cluster?.kind).toBe('cluster')
    if (cluster?.kind === 'cluster') {
      expect(cluster.waypoints).toHaveLength(2)
      expect(cluster.counts).toEqual({ public: 1, personal: 1, shared: 0 })
      expect(cluster.isColocated).toBe(false)
    }

    // 放大到 6 px/格：a 与 b 相距 108px > 66px，自动拆开成独立标点
    const zoomedIn = clusterVisibleWaypoints(wps, { centerX: 10, centerZ: 0, pxPerBlock: 6 }, 900, 600)
    expect(zoomedIn.every((m) => m.kind === 'single')).toBe(true)
  })

  it('automatically merges distant waypoints into one cluster when zoomed far out', () => {
    const wps = [
      makeWp('a', 0, 0, 'public'),
      makeWp('b', 120, 20, 'public'),
      makeWp('c', 200, -10, 'personal'),
    ]
    // 缩小到 0.25 px/格：200 格仅 50px，全部自动合并为 1 个聚合气泡
    const zoomedOut = clusterVisibleWaypoints(
      wps,
      { centerX: 100, centerZ: 0, pxPerBlock: 0.25 },
      900,
      600,
    )
    expect(zoomedOut).toHaveLength(1)
    expect(zoomedOut[0].kind).toBe('cluster')
    if (zoomedOut[0].kind === 'cluster') {
      expect(zoomedOut[0].waypoints).toHaveLength(3)
      expect(zoomedOut[0].counts).toEqual({ public: 2, personal: 1, shared: 0 })
    }
  })

  it('computes expand camera that zooms into cluster bounds and flags colocated points', () => {
    const wps = [makeWp('a', 10, 20, 'public'), makeWp('b', 10, 20, 'personal')]
    const items = clusterVisibleWaypoints(wps, { centerX: 10, centerZ: 20, pxPerBlock: 4 }, 800, 600)
    expect(items).toHaveLength(1)
    const item = items[0]
    expect(item.kind).toBe('cluster')
    if (item.kind === 'cluster') {
      expect(item.isColocated).toBe(true)
      const cam = computeExpandCamera(item, { centerX: 10, centerZ: 20, pxPerBlock: 4 }, 800, 600)
      expect(cam.pxPerBlock).toBeGreaterThan(4)
    }
  })
})
