/** 采样点位 v2 坐标接口封装：迁移、回执核对、布点资格与旧页面详情。 */
import { request } from './client'

export type PointView = {
  点位ID: number
  点位编号: string
  登记编号: string
  原始坐标标签: string
  纬度: number | null
  经度: number | null
  坐标系: string | null
  坐标状态: string
  坐标来源: string
  未定位原因: string
  校验失败详情: { 原始值: string; 原因: string } | null
  采用测绘编号: string | null
  迁移回执编号: string | null
  坐标身份指纹: string
}

export type Receipt = {
  回执编号: string
  点位编号: string
  迁移批次: string
  结论: string
  坐标状态: string
  采用测绘编号: string | null
  核对码: string
  复核次数: number
  创建时间: string
}

export type Eligibility = {
  点位ID: number
  点位编号: string
  可用于新布点: boolean
  原因: string
  迁移回执编号: string | null
  回执核对: { 核对码: string | null; 核对通过: boolean; 复核次数: number }
  坐标状态: string
  纬度: number | null
  经度: number | null
  坐标系: string | null
}

export type VerifyResult = {
  回执编号: string
  核对通过: boolean
  复核次数: number
  最近复核时间: string
  结论: string
  采用测绘编号: string | null
}

async function readJson<T>(response: Response, fallback: string): Promise<T> {
  if (!response.ok) throw new Error(`${fallback}（${response.status}）`)
  return (await response.json()) as T
}

export async function listPoints(): Promise<PointView[]> {
  const response = await request('/api/v2/sample-points')
  return (await readJson<{ items: PointView[] }>(response, '点位列表读取失败')).items
}

export async function loadPoint(pointId: number): Promise<PointView & { 迁移回执: Receipt[] }> {
  const response = await request(`/api/v2/sample-points/${pointId}`)
  return await readJson(response, '点位详情读取失败')
}

export async function loadEligibility(pointId: number): Promise<Eligibility> {
  const response = await request(`/api/v2/sample-points/${pointId}/deployment-eligibility`)
  return await readJson(response, '布点资格读取失败')
}

export async function migratePoint(pointId: number, operator = '管理员'): Promise<Receipt> {
  const response = await request(`/api/v2/sample-points/${pointId}/migrate`, {
    method: 'POST',
    body: JSON.stringify({ values: { 办理人: operator } }),
  })
  return (await readJson<{ entry: Receipt }>(response, '迁移办理失败')).entry
}

export async function verifyReceipt(receiptNo: string): Promise<VerifyResult> {
  const response = await request(`/api/v2/migrations/${receiptNo}/verify`, { method: 'POST' })
  return await readJson(response, '回执核对失败')
}
