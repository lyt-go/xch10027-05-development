<template>
  <div class="voyage-handover-panel" data-testid="voyage-handover-panel">
    <h3 class="dash-title">航次样品交接与结案回执</h3>
    <p class="panel-hint">
      船长完成航次时在此查看样品去向回执；已签收但未鉴定的补件跟随真实接手人处理。
      点击「交接详情 / 回执」进入航次交接详情页，回包中断后可凭原提交请求号继续。
    </p>
    <p v-if="error" class="error-text">{{ error }}</p>
    <div v-if="loading" class="muted">正在读取交接状态…</div>
    <div v-else class="vh-grid">
      <article
        v-for="item in voyages"
        :key="item.voyage_no"
        class="vh-card"
        :class="{ closed: item.handover.closed, warn: item.handover.pending_identification > 0 }"
        :data-testid="`voyage-handover-card-${item.voyage_no}`"
      >
        <div class="vh-card-head">
          <strong>{{ item.voyage_no }}</strong>
          <span class="vh-status">{{ item.status || item.voyage_status || '档案未登记' }}</span>
        </div>
        <span class="vh-ship">{{ item.船舶名称 || '—' }} · {{ item.调查海域 || '—' }}</span>
        <div class="vh-stats">
          <span>样品 {{ item.handover.registered_samples }}</span>
          <span class="vh-ok">签收计入 {{ item.handover.signed_samples }}</span>
          <span :class="item.handover.pending_identification ? 'vh-warn' : ''">待鉴定 {{ item.handover.pending_identification }}</span>
          <span>回执 {{ item.handover.receipt_count }}</span>
        </div>
        <div class="vh-actions">
          <RouterLink
            class="btn primary vh-link"
            :to="`/handover/voyage/${encodeURIComponent(item.voyage_no)}`"
            :data-testid="`open-handover-${item.voyage_no}`"
          >
            交接详情 / 结案回执
          </RouterLink>
        </div>
      </article>
      <p v-if="!voyages.length" class="empty-state">暂无航次交接数据。</p>
    </div>
    <div class="vh-foot">
      <RouterLink class="link" to="/handover" data-testid="open-handover-home">进入交接补件处理台 →</RouterLink>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import { handoverApi, type VoyageHandoverItem } from '@/api/handover'

const voyages = ref<VoyageHandoverItem[]>([])
const loading = ref(false)
const error = ref('')

onMounted(async () => {
  loading.value = true
  try {
    const res = await handoverApi.listVoyages()
    voyages.value = res.items
  } catch (e) {
    error.value = e instanceof Error ? e.message : '交接状态读取失败'
  } finally {
    loading.value = false
  }
})
</script>

<style scoped>
.voyage-handover-panel {
  background: linear-gradient(135deg, #eef6f1 0%, #f7fbf8 100%);
  border: 1px solid #cfe0d6;
  border-radius: 8px;
  padding: 16px;
  margin-bottom: 16px;
}
.dash-title {
  margin: 0 0 6px;
  font-size: 15px;
  color: #173c32;
  border-bottom: 2px solid #175849;
  padding-bottom: 6px;
}
.panel-hint { margin: 0 0 12px; font-size: 12px; color: #50665e; }
.vh-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 10px; }
.vh-card {
  background: #fff; border-radius: 6px; padding: 10px 12px;
  border-left: 3px solid #94a3b8; display: flex; flex-direction: column; gap: 4px; font-size: 12px;
}
.vh-card.closed { border-left-color: #16a34a; }
.vh-card.warn { border-left-color: #d97706; }
.vh-card-head { display: flex; justify-content: space-between; align-items: center; }
.vh-card-head strong { font-size: 14px; color: #173c32; }
.vh-status { font-size: 10px; padding: 1px 7px; border-radius: 10px; background: #eef2f0; color: #50665e; }
.vh-ship { color: #64748b; }
.vh-stats { display: flex; flex-wrap: wrap; gap: 4px 10px; color: #334155; margin: 2px 0 6px; }
.vh-ok { color: #166534; font-weight: 700; }
.vh-warn { color: #b45309; font-weight: 700; }
.vh-actions { margin-top: auto; }
.vh-link { display: inline-block; font-size: 12px; padding: 5px 10px; text-decoration: none; }
.vh-foot { margin-top: 10px; }
.muted { color: var(--muted); font-size: 12px; }
</style>
