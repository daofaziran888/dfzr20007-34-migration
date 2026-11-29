<template>
  <section class="v2-panel">
    <header class="v2-head">
      <div>
        <h3>采样点位 v2 坐标与迁移回执</h3>
        <p class="page-desc">
          迁移只折算能严格解析的旧坐标；占位标签保持未定位，校验失败不折算成有效经纬度。
        </p>
      </div>
      <button class="btn" type="button" data-testid="v2-refresh" @click="reload">刷新</button>
    </header>

    <p v-if="errorMessage" class="error-text">{{ errorMessage }}</p>

    <table class="data-table">
      <thead>
        <tr>
          <th>点位编号</th><th>原始坐标标签</th><th>坐标状态</th><th>纬度 / 经度</th>
          <th>坐标系</th><th>采用测绘</th><th>迁移回执</th><th>可用于新布点</th><th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="point in points" :key="point.点位ID" :data-testid="`v2-point-${point.点位编号}`">
          <td>{{ point.点位编号 }}</td>
          <td>{{ point.原始坐标标签 }}</td>
          <td>{{ point.坐标状态 }}<span v-if="point.未定位原因" class="v2-reason">（{{ point.未定位原因 }}）</span></td>
          <td>{{ formatCoord(point) }}</td>
          <td>{{ point.坐标系 ?? '—' }}</td>
          <td>{{ point.采用测绘编号 ?? '—' }}</td>
          <td>{{ point.迁移回执编号 ?? '—' }}</td>
          <td>{{ eligibilityText(point) }}</td>
          <td class="row-actions">
            <button class="link" type="button" :data-testid="`v2-migrate-${point.点位编号}`" @click="migrate(point)">
              办理迁移
            </button>
            <button
              v-if="point.迁移回执编号"
              class="link"
              type="button"
              :data-testid="`v2-verify-${point.点位编号}`"
              @click="verify(point)"
            >
              核对回执
            </button>
          </td>
        </tr>
      </tbody>
    </table>

    <p v-if="verifyResult" class="v2-verify" data-testid="v2-verify-result">
      回执 {{ verifyResult.回执编号 }}：核对{{ verifyResult.核对通过 ? '通过' : '不通过' }}，
      累计复核 {{ verifyResult.复核次数 }} 次
    </p>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import {
  listPoints,
  loadEligibility,
  migratePoint,
  verifyReceipt,
  type Eligibility,
  type PointView,
  type VerifyResult,
} from '@/api/point-v2'

const points = ref<PointView[]>([])
const eligibility = ref<Record<number, Eligibility>>({})
const errorMessage = ref('')
const verifyResult = ref<VerifyResult | null>(null)

function formatCoord(point: PointView) {
  if (point.纬度 === null || point.经度 === null) return '—（未定位）'
  return `${point.纬度}, ${point.经度}`
}

function eligibilityText(point: PointView) {
  const item = eligibility.value[point.点位ID]
  if (!item) return '—'
  return item.可用于新布点 ? '是' : '否'
}

async function reload() {
  errorMessage.value = ''
  try {
    points.value = await listPoints()
    const entries = await Promise.all(
      points.value.map(async (point) => [point.点位ID, await loadEligibility(point.点位ID)] as const),
    )
    eligibility.value = Object.fromEntries(entries)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '点位数据读取失败'
  }
}

async function migrate(point: PointView) {
  errorMessage.value = ''
  try {
    await migratePoint(point.点位ID)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '迁移办理失败'
  }
}

async function verify(point: PointView) {
  errorMessage.value = ''
  if (!point.迁移回执编号) return
  try {
    verifyResult.value = await verifyReceipt(point.迁移回执编号)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '回执核对失败'
  }
}

onMounted(reload)
</script>

<style scoped>
.v2-panel { margin: 18px 0; padding: 14px; background: #fff; border: 1px solid var(--border); border-radius: 8px; }
.v2-head { display: flex; justify-content: space-between; align-items: flex-start; }
.v2-head h3 { margin: 0; font-size: 15px; }
.v2-reason { color: var(--muted); font-size: 12px; }
.v2-verify { margin-top: 10px; font-size: 13px; color: #0b5f2a; }
</style>
