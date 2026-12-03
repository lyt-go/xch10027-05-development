/** 交接补件（航次样品签收 / 结案回执 / 鉴定更正补件）接口封装。 */
import { request } from './client'

export interface HandoverSummary {
  registered_samples: number
  signed_samples: number
  unsigned_samples: number
  pending_identification: number
  identified_samples: number
  supplements: number
  supplements_applied: number
  closure_count: number
  receipt_count: number
  unique_sign_records?: number
  latest_receipt_no: string | null
  latest_request_id: string | null
  closed: boolean
}

export interface HandoverSign {
  sign_id: string
  receiver: string
  receiver_org?: string
  signed_at: string
  sign_location?: string
  note?: string
  source?: string
}

export interface HandoverSample {
  id: number
  sample_code: string
  voyage_no: string
  sample_kind: string
  station?: string
  gear?: string
  depth?: string
  collector?: string
  collected_at?: string
  created_at?: string
  registered_by?: string
  note?: string
  plankton_entry_id?: number | null
  status: string
  sign: HandoverSign | null
  identification?: {
    status: string
    correction?: Record<string, string> | null
    supplement_id?: number | null
    supplement_no?: string
    reported_by?: string
    reported_at?: string
    applied_at?: string | null
    applied_by?: string
  }
  same_code_other_voyages?: { sample_id: number; voyage_no: string; sign_id?: string; receiver?: string }[]
}

export interface ReceiptLine {
  line_id: string
  sample_id: number
  sample_code: string
  sample_kind: string
  counted: boolean
  handover_state: string
  destination: string
  receiver: string | null
  receiver_org?: string | null
  sign_id: string | null
  signed_at: string | null
  sign_location?: string | null
  identification_status: string
  identification_species?: string | null
  supplement_id?: number | null
  supplement_no?: string
}

export interface CrossVoyageExcluded {
  sample_id: number
  sample_code: string
  belongs_to_voyage: string
  receiver?: string
  signed_at?: string
  reason: string
}

export interface ClosureReceipt {
  id: number
  receipt_no: string
  kind: 'closure' | 'reissue' | string
  document_kind: string
  status: string
  voyage_no: string
  voyage_id?: number
  voyage_name?: string
  request_id: string
  original_request_id?: string
  original_receipt_no?: string | null
  captain?: string
  operator?: string
  reason?: string
  submitted_at: string
  issued_at: string
  reissued_at?: string | null
  round: { round_id: string; sequence: number }
  summary: HandoverSummary
  lines: ReceiptLine[]
  cross_voyage_excluded: CrossVoyageExcluded[]
  note?: string
  counts_fingerprint?: string
}

export interface Supplement {
  id: number
  supplement_no: string
  kind: string
  voyage_no: string
  sample_id: number
  sample_code: string
  sign_id: string
  owner_receiver: string
  owner_org?: string
  requested_receiver?: string | null
  routing_note: string
  reported_by: string
  reported_at: string
  received_at?: string
  correction: Record<string, string>
  note?: string
  request_id: string
  status: '已报来' | '已补入' | string
  applied_at?: string | null
  applied_by?: string | null
}

export interface TimelineEvent {
  id: string
  at: string
  source: 'on_site' | 'land' | 'voyage' | 'system' | string
  source_label: string
  type: string
  title: string
  actor?: string
  detail?: string
  refs?: Record<string, unknown>
  order?: number
}

export interface VoyageHandoverItem {
  voyage_no: string
  id?: number
  航次编号?: string
  调查海域?: string
  起止日期?: string
  调查目标?: string
  参与人员?: string
  船舶名称?: string
  航次状态?: string
  status?: string
  备注说明?: string
  voyage_status?: string
  handover: HandoverSummary
}

export interface VoyageDetail {
  voyage_no: string
  voyage: Record<string, unknown> | null
  summary: HandoverSummary
  samples: HandoverSample[]
  receipts: ClosureReceipt[]
  supplements: Supplement[]
  pending_identifications: {
    sample_id: number
    sample_code: string
    sign_id: string
    owner_receiver: string
    owner_org?: string
    signed_at: string
    identification_status: string
    supplement_id?: number | null
  }[]
  timeline: TimelineEvent[]
}

export interface ApiEnvelope<T> {
  ok: boolean
  message: string
  details?: Record<string, unknown>
  [key: string]: unknown
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await request(path, init)
  const data = (await response.json().catch(() => null)) as (T & { detail?: string }) | null
  if (!response.ok) {
    throw new Error(data?.detail || `接口返回 ${response.status}`)
  }
  return data as T
}

function postJson<T>(path: string, body: Record<string, unknown>): Promise<T> {
  return requestJson<T>(path, { method: 'POST', body: JSON.stringify(body) })
}

export const handoverApi = {
  listVoyages(keyword = ''): Promise<ApiEnvelope<never> & { items: VoyageHandoverItem[]; total: number }> {
    const query = keyword ? `?keyword=${encodeURIComponent(keyword)}` : ''
    return requestJson(`/api/handover/voyages${query}`)
  },

  voyageDetail(voyageNo: string): Promise<ApiEnvelope<never> & VoyageDetail> {
    return requestJson(`/api/handover/voyages/${encodeURIComponent(voyageNo)}`)
  },

  timeline(voyageNo: string): Promise<ApiEnvelope<never> & { events: TimelineEvent[]; total: number }> {
    return requestJson(`/api/handover/voyages/${encodeURIComponent(voyageNo)}/timeline`)
  },

  listSamples(voyageNo?: string): Promise<ApiEnvelope<never> & { items: HandoverSample[]; total: number }> {
    const query = voyageNo ? `?voyage_no=${encodeURIComponent(voyageNo)}` : ''
    return requestJson(`/api/handover/samples${query}`)
  },

  registerSample(body: Record<string, unknown>): Promise<ApiEnvelope<never> & { sample: HandoverSample; replayed: boolean }> {
    return postJson('/api/handover/samples', body)
  },

  signSample(sampleId: number, body: Record<string, unknown>): Promise<ApiEnvelope<never> & { sample: HandoverSample; replayed: boolean }> {
    return postJson(`/api/handover/samples/${sampleId}/sign`, body)
  },

  signByCode(body: Record<string, unknown>): Promise<ApiEnvelope<never> & { sample: HandoverSample; replayed: boolean }> {
    return postJson('/api/handover/sign', body)
  },

  submitClosure(body: Record<string, unknown>): Promise<ApiEnvelope<never> & { receipt: ClosureReceipt; replayed: boolean }> {
    return postJson('/api/handover/closures', body)
  },

  closureByRequest(requestId: string): Promise<ApiEnvelope<never> & { receipt: ClosureReceipt | null; voyage_no?: string; pending_identifications?: VoyageDetail['pending_identifications'] }> {
    return requestJson(`/api/handover/closures/by-request/${encodeURIComponent(requestId)}`)
  },

  receipt(receiptNo: string): Promise<ApiEnvelope<never> & { receipt: ClosureReceipt }> {
    return requestJson(`/api/handover/receipts/${encodeURIComponent(receiptNo)}`)
  },

  reissueReceipt(receiptId: number, body: Record<string, unknown>): Promise<ApiEnvelope<never> & { receipt: ClosureReceipt; replayed: boolean }> {
    return postJson(`/api/handover/receipts/${receiptId}/reissue`, body)
  },

  listSupplements(voyageNo?: string): Promise<ApiEnvelope<never> & { items: Supplement[]; total: number }> {
    const query = voyageNo ? `?voyage_no=${encodeURIComponent(voyageNo)}` : ''
    return requestJson(`/api/handover/supplements${query}`)
  },

  reportSupplement(body: Record<string, unknown>): Promise<ApiEnvelope<never> & { supplement: Supplement; routing?: { owner_receiver: string; owner_org?: string; bound_sign_id: string; routing_note: string }; replayed: boolean }> {
    return postJson('/api/handover/supplements', body)
  },

  applySupplement(supplementId: number, body: Record<string, unknown> = {}): Promise<ApiEnvelope<never> & { supplement: Supplement; replayed: boolean }> {
    return postJson(`/api/handover/supplements/${supplementId}/apply`, body)
  },

  invariants(): Promise<ApiEnvelope<never> & { ok: boolean; violations: string[]; voyages: unknown[]; counts: Record<string, number> }> {
    return requestJson('/api/handover/invariants')
  },
}

/** 生成客户端原提交请求号：回包中断后凭它找回原回执。 */
export function makeRequestId(prefix: string, voyageNo: string): string {
  const stamp = new Date().toISOString().replace(/[-:T.Z]/g, '').slice(0, 14)
  const rand = Math.random().toString(36).slice(2, 6).toUpperCase()
  return `REQ-${prefix}-${voyageNo.replace(/[^0-9A-Za-z一-鿿]+/g, '')}-${stamp}-${rand}`
}

/** datetime-local 输入框默认值（本地时间，精确到分钟）。 */
export function nowLocalInput(): string {
  const d = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}

/** 把 ISO/本地化时间格式化成更易读的形式。 */
export function formatTime(value?: string | null): string {
  if (!value) return '—'
  return String(value).replace('T', ' ').slice(0, 16)
}
