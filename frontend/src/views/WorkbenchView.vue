<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
            <button
              v-if="meta.key === 'checklist' && row.status === '已确认'"
              class="link"
              type="button"
              :data-testid="`reopen-${row.id}`"
              @click="openReopen(row)"
            >
              重开验收
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table>

    <section v-if="meta.key === 'handover'" class="receipt-panel" data-testid="receipt-panel">
      <h3>交场回执回查</h3>
      <p class="page-desc">
        按原交场单号持续回查办理回执：交场单、验收签收记录与回执一一对应；
        尚未出具回执时可按原编号继续办理。
      </p>
      <form class="filter-bar" @submit.prevent="queryReceipt">
        <label class="filter-item">
          <span>交场单号</span>
          <input
            v-model="receiptQueryId"
            data-testid="receipt-query-id"
            placeholder="输入交场单ID，如 1"
          />
        </label>
        <button class="btn" data-testid="receipt-query" type="submit">回查回执</button>
      </form>
      <p v-if="receiptError" class="error-text">{{ receiptError }}</p>
      <div v-if="receiptInfo" class="receipt-view">
        <template v-if="receiptInfo.issued && receiptInfo.receipt">
          <dl class="receipt-head">
            <div><dt>回执编号</dt><dd data-testid="receipt-no">{{ receiptInfo.receipt['回执编号'] }}</dd></div>
            <div><dt>验收编号</dt><dd data-testid="receipt-acceptance-no">{{ receiptInfo.receipt['验收编号'] }}</dd></div>
            <div><dt>交场单</dt><dd>{{ receiptInfo.receipt['登记编号'] }}</dd></div>
            <div><dt>展位</dt><dd>{{ receiptInfo.receipt.booth_no }}</dd></div>
            <div><dt>接场人</dt><dd>{{ receiptInfo.receipt['接收人员'] }}</dd></div>
            <div><dt>交接时刻</dt><dd>{{ receiptInfo.receipt['交接时刻'] }}</dd></div>
          </dl>
          <p
            :class="receiptInfo.same_processing ? 'text-success' : 'text-danger'"
            data-testid="same-processing"
          >
            {{ receiptInfo.message }}
          </p>
          <h4>核销签收记录</h4>
          <table class="data-table">
            <thead>
              <tr><th>验收条目</th><th>登记编号</th><th>验收编号</th><th>负责人</th></tr>
            </thead>
            <tbody>
              <tr v-for="signoff in receiptInfo.receipt['核销签收']" :key="String(signoff.checklist_id)">
                <td>{{ signoff['验收条目'] }}</td>
                <td>{{ signoff['登记编号'] }}</td>
                <td>{{ signoff['验收编号'] }}</td>
                <td>{{ signoff['负责人'] }}</td>
              </tr>
            </tbody>
          </table>
        </template>
        <p v-else class="empty-state" data-testid="receipt-not-issued">{{ receiptInfo.message }}</p>
        <div v-if="receiptInfo.rechecks?.length" class="recheck-list">
          <h4>复验请求记录</h4>
          <ul>
            <li v-for="recheck in receiptInfo.rechecks" :key="recheck.id">
              {{ recheck['验收条目'] }}｜补验原因：{{ recheck['补验原因'] }}｜状态：{{ recheck.status }}
              <span v-if="recheck.conflict">｜{{ recheck.conflict }}</span>
            </li>
          </ul>
        </div>
      </div>
    </section>

    <div v-if="reopenTarget" class="modal-backdrop" data-testid="reopen-modal">
      <form class="modal" @submit.prevent="submitReopen">
        <h3>重开验收（复验请求）</h3>
        <p>验收条目：{{ reopenTarget['验收条目'] }}</p>
        <label class="create-field">
          <span>补验原因</span>
          <input
            v-model="reopenReason"
            data-testid="reopen-reason"
            required
            placeholder="必填：说明补验原因"
          />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="reopenTarget = null">取消</button>
          <button class="btn primary" data-testid="submit-reopen" type="submit" :disabled="reopening">
            {{ reopening ? '提交中…' : '提交复验请求' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import { fetchHandoverReceipt, reopenChecklistItem } from '@/api/exhibition-client'
import type { HandoverReceiptQuery } from '@/data/exhibition-types'
import type { EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === meta.statuses[meta.statuses.length - 1]).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    await reload()
    // 交场确认成功后立即带出回执，接班人可按原编号持续回查
    if (meta.key === 'handover' && action === '完成交场') {
      receiptQueryId.value = String(row.id)
      await queryReceipt()
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

// 交场回执持续回查：按原交场单号核对回执、核销签收与复验记录
const receiptQueryId = ref('')
const receiptInfo = ref<HandoverReceiptQuery | null>(null)
const receiptError = ref('')

async function queryReceipt() {
  receiptError.value = ''
  receiptInfo.value = null
  const id = Number(receiptQueryId.value)
  if (!id) {
    receiptError.value = '请输入要回查的交场单号'
    return
  }
  try {
    receiptInfo.value = await fetchHandoverReceipt(id)
  } catch (error) {
    receiptError.value = error instanceof Error ? error.message : '回执回查失败'
  }
}

// 验收重开（复验请求）：已签收验收项凭补验原因重开
const reopenTarget = ref<EntryRow | null>(null)
const reopenReason = ref('')
const reopening = ref(false)

function openReopen(row: EntryRow) {
  reopenTarget.value = row
  reopenReason.value = ''
  errorMessage.value = ''
}

async function submitReopen() {
  if (!reopenTarget.value) return
  reopening.value = true
  errorMessage.value = ''
  try {
    const result = await reopenChecklistItem(Number(reopenTarget.value.id), reopenReason.value)
    if (!result.ok) {
      // 复验请求与现场接班签字冲突等业务驳回，直接展示原因
      errorMessage.value = result.reason
    }
    reopenTarget.value = null
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '复验请求提交失败'
  } finally {
    reopening.value = false
  }
}

async function reload() {
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>

<style scoped>
.receipt-panel {
  margin-top: 16px;
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 16px;
}
.receipt-panel h3 { margin: 0 0 4px; }
.receipt-panel h4 { margin: 12px 0 8px; color: #333; }
.receipt-view { margin-top: 12px; }
.receipt-head {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  gap: 8px;
  margin: 0 0 8px;
}
.receipt-head dt { font-size: 12px; color: var(--muted); }
.receipt-head dd { margin: 0; font-size: 14px; font-weight: 600; }
.recheck-list ul { margin: 0; padding-left: 18px; font-size: 13px; }
.text-success { color: #52c41a; }
.text-danger { color: #f5222d; }
</style>
