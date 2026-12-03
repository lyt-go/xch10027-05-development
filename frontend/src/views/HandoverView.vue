<template>
  <section class="page handover-page" data-testid="handover-page">
    <header class="page-head">
      <div>
        <h2>交接补件处理</h2>
        <p class="page-desc">
          船长完成航次时取得说明样品去向的航次结案回执；陆组对已签收样品报来的鉴定更正作为补件，
          跟随签收记录交给真实接手人，补录与回执重发都不会把一次签收算成两份样品。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="handover-refresh" type="button" :disabled="loading" @click="refreshAll">
          {{ loading ? '加载中…' : '刷新' }}
        </button>
        <button class="btn primary" data-testid="handover-new-voyage" type="button" @click="openVoyageCreate">
          登记调查航次
        </button>
      </div>
    </header>

    <!-- 航次选择 -->
    <div class="voyage-selector" data-testid="voyage-selector">
      <button
        v-for="item in voyages"
        :key="item.voyage_no"
        type="button"
        class="voyage-chip"
        :class="{ active: selectedVoyage === item.voyage_no }"
        :data-testid="`voyage-option-${item.voyage_no}`"
        @click="selectVoyage(item.voyage_no)"
      >
        <strong>{{ item.voyage_no }}</strong>
        <span class="chip-ship">{{ item.船舶名称 || item.voyage_status || '航次档案未登记' }}</span>
        <span class="chip-badges">
          <em class="chip-count">签收 {{ item.handover.signed_samples }}/{{ item.handover.registered_samples }}</em>
          <em v-if="item.handover.pending_identification > 0" class="chip-warn">待鉴定 {{ item.handover.pending_identification }}</em>
          <em v-if="item.handover.closed" class="chip-ok">已结案</em>
        </span>
      </button>
      <p v-if="!voyages.length && !loading" class="empty-state">
        还没有航次交接数据，可先「登记调查航次」（例如 V-27），再登记浮游样品。
      </p>
    </div>

    <p v-if="errorMessage" class="error-text handover-alert" role="alert" data-testid="handover-error">{{ errorMessage }}</p>
    <p v-if="successMessage" class="success-text handover-alert" role="status" data-testid="handover-success">{{ successMessage }}</p>

    <!-- 未选航次：操作指引 + 航次总表 -->
    <div v-if="!selectedVoyage" class="guide-panel">
      <h3>交接补件闭环（V-27 / net_8 场景）</h3>
      <ol class="guide-steps">
        <li>在「调查航次」登记 <b>V-27</b> 并推进到执行中；在本页为 V-27 登记两份浮游样品（如 <code>net_8</code>、<code>net_9</code>）。</li>
        <li>现场只对 <code>net_8</code> 做签收，写明真实接手人（如陆上浮游鉴定组·林鉴定）与现场签收时点；<code>net_9</code> 不签收。</li>
        <li>船长提交结案，系统按航次精确隔离：只有 V-27 名下已签收的 <code>net_8</code> 计入当轮；另一航次（如 V-26）的同号 <code>net_8</code> 只列排除项。</li>
        <li>陆组同一时间报来 <code>net_8</code> 鉴定更正补件，补件绑定签收单并归给真实接手人；结案回执显示未办鉴定的归属。</li>
        <li>回包中断后重新打开本航次详情，可凭回执上的原提交请求号查询原请求、同号重试，并继续把鉴定补入航次材料。</li>
      </ol>
      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr><th>航次编号</th><th>海域 / 船舶</th><th>登记样品</th><th>已签收（当轮）</th><th>待办鉴定</th><th>回执</th><th>操作</th></tr>
          </thead>
          <tbody>
            <tr v-for="item in voyages" :key="item.voyage_no" :data-testid="`voyage-row-${item.voyage_no}`">
              <td><b>{{ item.voyage_no }}</b></td>
              <td>{{ item.调查海域 || '—' }}<br /><small>{{ item.船舶名称 || '—' }}</small></td>
              <td>{{ item.handover.registered_samples }}</td>
              <td><span class="count-badge yes">{{ item.handover.signed_samples }}</span></td>
              <td><span :class="item.handover.pending_identification ? 'count-badge no' : 'count-badge yes'">{{ item.handover.pending_identification }}</span></td>
              <td>{{ item.handover.receipt_count }} 张<small v-if="item.handover.latest_receipt_no">（{{ item.handover.latest_receipt_no }}）</small></td>
              <td class="row-actions">
                <button class="link" type="button" :data-testid="`open-voyage-${item.voyage_no}`" @click="selectVoyage(item.voyage_no)">打开航次交接详情</button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <template v-else>
      <!-- 回包中断恢复条 -->
      <div v-if="interrupted" class="interrupt-bar" data-testid="interrupt-recovery">
        <span class="interrupt-icon">⚠</span>
        <div class="interrupt-text">
          <strong>回包中断：</strong>结案请求 <code>{{ interrupted.requestId }}</code> 的响应未收到。
          服务端按请求号幂等，查询或重试都不会重复计样。
        </div>
        <div class="interrupt-actions">
          <button class="btn" type="button" data-testid="interrupt-query" @click="queryRequest(interrupted.requestId)">查询原提交请求</button>
          <button class="btn primary" type="button" data-testid="interrupt-retry" @click="retryClosure">用同一请求号重试</button>
          <button class="btn ghost" type="button" @click="interrupted = null">关闭</button>
        </div>
      </div>

      <!-- 航次头与统计 -->
      <div v-if="detail" class="voyage-head-card" data-testid="voyage-detail-head">
        <div class="voyage-head-main">
          <h3>
            {{ detail.voyage_no }}
            <span class="status-tag" :class="voyageStatusClass">{{ voyageStatusText }}</span>
          </h3>
          <p class="muted">
            {{ detail.voyage?.['调查海域'] ?? '航次档案未登记' }} ·
            {{ detail.voyage?.['船舶名称'] ?? '—' }} ·
            {{ detail.voyage?.['起止日期'] ?? '—' }}
          </p>
          <p class="muted">调查目标：{{ detail.voyage?.['调查目标'] ?? '—' }}；参与人员：{{ detail.voyage?.['参与人员'] ?? '—' }}</p>
        </div>
        <div class="stat-row handover-stats">
          <article class="stat-card"><span class="stat-label">登记样品</span><strong class="stat-value">{{ summary.registered_samples }}</strong></article>
          <article class="stat-card"><span class="stat-label">现场签收 / 计入当轮</span><strong class="stat-value ok-text">{{ summary.signed_samples }}</strong></article>
          <article class="stat-card"><span class="stat-label">未签收</span><strong class="stat-value">{{ summary.unsigned_samples }}</strong></article>
          <article class="stat-card"><span class="stat-label">待办鉴定</span><strong class="stat-value" :class="summary.pending_identification ? 'warn-text' : ''">{{ summary.pending_identification }}</strong></article>
          <article class="stat-card"><span class="stat-label">补件 / 已补入</span><strong class="stat-value">{{ summary.supplements }} / {{ summary.supplements_applied }}</strong></article>
          <article class="stat-card"><span class="stat-label">回执文书</span><strong class="stat-value">{{ summary.receipt_count }}</strong></article>
        </div>
      </div>

      <!-- 操作条 -->
      <div class="action-bar">
        <button class="btn primary" type="button" data-testid="open-register-sample" @click="openSampleCreate">登记浮游样品</button>
        <button class="btn primary" type="button" data-testid="submit-closure" @click="openClosure">船长提交结案 · 出具回执</button>
        <div class="request-query">
          <input
            v-model="queryRequestId"
            type="text"
            data-testid="query-request-input"
            placeholder="从航次结案回执查询原提交请求号"
            @keydown.enter="queryRequest(queryRequestId)"
          />
          <button class="btn" type="button" data-testid="query-request" @click="queryRequest(queryRequestId)">查询原请求</button>
        </div>
      </div>

      <!-- 原请求查询结果 -->
      <div v-if="queryResult" class="query-result" data-testid="query-result">
        <div class="query-result-head">
          <strong>原提交请求 <code>{{ queryResult.request_id }}</code> 对应回执</strong>
          <button class="link" type="button" @click="queryResult = null">收起</button>
        </div>
        <p>
          回执单号 <b>{{ queryResult.receipt_no }}</b>（{{ queryResult.kind === 'closure' ? '结案回执' : '重发回执' }}）；
          当轮计入签收 <b class="ok-text">{{ queryResult.summary.signed_samples }}</b> 份：
          <span v-for="line in queryResult.lines.filter((l) => l.counted)" :key="line.line_id" class="query-line">
            {{ line.sample_code }} → {{ line.receiver }}
          </span>
        </p>
        <button class="btn" type="button" @click="scrollToReceipt(queryResult.id)">在下方回执中查看</button>
      </div>

      <section v-if="loading && !detail" class="panel" data-testid="detail-loading">正在加载航次交接详情…</section>
      <template v-if="detail">
      <!-- 未办鉴定归属 -->
      <section v-if="detail.pending_identifications.length" class="panel pending-panel" data-testid="pending-identifications">
        <h3>结案后复核：未办鉴定归哪位接手人</h3>
        <ul class="pending-list">
          <li v-for="p in detail.pending_identifications" :key="p.sign_id" :data-testid="`pending-id-${p.sample_code}`">
            <span class="pending-code">{{ p.sample_code }}</span>
            已于 <b>{{ formatTime(p.signed_at) }}</b> 现场签收给
            <b class="owner-name">{{ p.owner_org ? p.owner_org + ' · ' : '' }}{{ p.owner_receiver }}</b>
            （签收单 {{ p.sign_id }}）；鉴定尚未写进航次材料，
            <b>未办鉴定归 {{ p.owner_receiver }}</b> 处理。
            <button class="link" type="button" :data-testid="`pending-report-${p.sample_code}`" @click="openSupplement(p.sample_code)">报来鉴定更正</button>
          </li>
        </ul>
      </section>

      <!-- 回执 -->
      <section class="panel" data-testid="receipt-section">
        <h3>航次结案回执（说明样品去向）</h3>
        <article
          v-for="rc in detail?.receipts ?? []"
          :key="rc.id"
          class="receipt-card"
          :class="['kind-' + rc.kind, { highlighted: queryResult?.id === rc.id }]"
          :id="`receipt-card-${rc.id}`"
          :data-testid="`receipt-card-${rc.id}`"
          :data-receipt-no="rc.receipt_no"
        >
          <header class="receipt-head">
            <div class="receipt-title">
              <strong data-testid="closure-receipt" class="receipt-no">{{ rc.receipt_no }}</strong>
              <span class="kind-tag" :class="rc.kind === 'closure' ? 'tag-closure' : 'tag-reissue'">
                {{ rc.kind === 'closure' ? '航次结案回执' : '交接回执重发' }}
              </span>
              <span class="round-tag">{{ rc.round.round_id }}</span>
            </div>
            <div class="receipt-actions">
              <button class="link" type="button" :data-testid="`query-receipt-request-${rc.id}`" @click="fillQuery(rc.request_id)">查询原请求</button>
              <button class="link" type="button" :data-testid="`reissue-receipt-${rc.id}`" @click="openReissue(rc)">重新发出回执</button>
            </div>
          </header>
          <div class="receipt-meta">
            <span>原提交请求号：<code data-testid="receipt-request-id">{{ rc.request_id }}</code></span>
            <span v-if="rc.original_receipt_no">重发自：{{ rc.original_receipt_no }}</span>
            <span>船长：{{ rc.captain || '—' }}</span>
            <span>结案提交：{{ formatTime(rc.submitted_at) }}</span>
            <span>回执出具：{{ formatTime(rc.issued_at) }}</span>
            <span v-if="rc.reissued_at">重发时点：{{ formatTime(rc.reissued_at) }}（{{ rc.operator || '—' }}）</span>
          </div>
          <div class="receipt-counts">
            <span>登记样品 <b>{{ rc.summary.registered_samples }}</b></span>
            <span class="count-ok">当轮计入签收 <b>{{ rc.summary.signed_samples }}</b>（唯一签收 {{ rc.summary.unique_sign_records }}）</span>
            <span>未签收 <b>{{ rc.summary.unsigned_samples }}</b></span>
            <span class="count-warn">待鉴定 <b>{{ rc.summary.pending_identification }}</b></span>
            <span>已补入鉴定 <b>{{ rc.summary.identified_samples }}</b></span>
          </div>
          <div class="table-scroll">
            <table class="data-table receipt-lines">
              <thead>
                <tr><th>样品</th><th>当轮计数</th><th>交接状态</th><th>样品去向 / 真实接手人</th><th>现场签收时点</th><th>鉴定时点 / 状态</th></tr>
              </thead>
              <tbody>
                <tr v-for="line in rc.lines" :key="line.line_id" :class="{ 'row-not-counted': !line.counted }">
                  <td><b>{{ line.sample_code }}</b></td>
                  <td><span class="count-badge" :class="line.counted ? 'yes' : 'no'">{{ line.counted ? '计入 1 份' : '不计入' }}</span></td>
                  <td>{{ line.handover_state }}</td>
                  <td>{{ line.destination }}</td>
                  <td>{{ formatTime(line.signed_at) }}</td>
                  <td>
                    {{ line.identification_status }}
                    <div v-if="line.identification_species" class="muted">物种：{{ line.identification_species }}</div>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <div v-if="rc.cross_voyage_excluded.length" class="cross-excluded" data-testid="cross-voyage-excluded">
            <strong>另一航次同号样品排除（不得用于本航次结案）：</strong>
            <ul>
              <li v-for="x in rc.cross_voyage_excluded" :key="`${x.sample_id}-${x.belongs_to_voyage}`">{{ x.reason }}</li>
            </ul>
          </div>
          <p v-if="rc.reason" class="receipt-reason">重发/说明：{{ rc.reason }}</p>
        </article>
        <p v-if="!detail?.receipts?.length" class="empty-state">
          尚未提交结案。船长在航次完成时点击「船长提交结案 · 出具回执」，系统将生成说明样品去向的结案回执。
        </p>
      </section>

      <!-- 样品与签收记录 -->
      <section class="panel" data-testid="sample-section">
        <h3>交接样品与现场签收记录</h3>
        <div class="table-scroll">
          <table class="data-table">
            <thead>
              <tr><th>样品编号</th><th>站位 / 网具 / 深度</th><th>采集人 / 采集时间</th><th>现场签收记录</th><th>陆上鉴定补入</th><th>操作</th></tr>
            </thead>
            <tbody>
              <tr v-for="s in detail.samples" :key="s.id" :data-testid="`handover-sample-${s.id}`">
                <td>
                  <b>{{ s.sample_code }}</b>
                  <span v-if="s.same_code_other_voyages?.length" class="cross-warn" :title="`同号样品还存在于：${s.same_code_other_voyages.map((o) => o.voyage_no).join('、')}`">
                    ⚠ 同号另见于 {{ s.same_code_other_voyages.map((o) => o.voyage_no).join('、') }}
                  </span>
                </td>
                <td>{{ s.station || '—' }}<br /><small class="muted">{{ s.gear || '—' }} · {{ s.depth || '—' }}</small></td>
                <td>{{ s.collector || '—' }}<br /><small class="muted">{{ formatTime(s.collected_at) }}</small></td>
                <td>
                  <template v-if="s.sign">
                    <span class="sign-tag">已签收</span>
                    <div>真实接手人：<b>{{ s.sign.receiver }}</b><span v-if="s.sign.receiver_org" class="muted">（{{ s.sign.receiver_org }}）</span></div>
                    <div class="muted">{{ s.sign.sign_id }} · {{ formatTime(s.sign.signed_at) }}<br />地点：{{ s.sign.sign_location || '—' }}</div>
                  </template>
                  <span v-else class="muted">未签收：不能计入结案当轮</span>
                </td>
                <td>
                  <span class="id-badge" :class="identificationClass(s)">{{ s.identification?.status || '未鉴定' }}</span>
                  <div v-if="s.identification?.correction?.['优势物种']" class="muted">更正物种：{{ s.identification.correction['优势物种'] }}</div>
                  <div v-if="s.identification?.applied_at" class="muted">补入时点：{{ formatTime(s.identification.applied_at) }}</div>
                </td>
                <td class="row-actions sample-actions">
                  <button v-if="!s.sign" class="link" type="button" :data-testid="`sign-sample-${s.id}`" @click="openSign(s)">现场签收</button>
                  <button
                    v-if="s.sign && s.identification?.status !== '已补入'"
                    class="link"
                    type="button"
                    :data-testid="`report-supplement-${s.id}`"
                    @click="openSupplement(s.sample_code)"
                  >
                    报鉴定更正
                  </button>
                  <button
                    v-if="pendingSupplement(s)"
                    class="link apply-link"
                    type="button"
                    :data-testid="`apply-supplement-${pendingSupplement(s)!.id}`"
                    @click="applySupplement(pendingSupplement(s)!.id)"
                  >
                    补入鉴定
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <!-- 补件台账 -->
      <section class="panel" data-testid="supplement-section">
        <h3>陆上鉴定更正补件台账</h3>
        <div v-for="p in detail.supplements" :key="p.id" class="supplement-card" :data-testid="`supplement-card-${p.id}`">
          <div class="supplement-head">
            <strong>{{ p.supplement_no }}</strong>
            <span class="id-badge" :class="p.status === '已补入' ? 'id-done' : 'id-pending'">{{ p.status }}</span>
            <span class="muted">样品 {{ p.sample_code }} · 签收单 {{ p.sign_id }}</span>
            <span class="muted">请求号 {{ p.request_id }}</span>
          </div>
          <p class="supplement-routing" data-testid="supplement-routing">
            补件归属真实接手人：<b class="owner-name">{{ p.owner_org ? p.owner_org + ' · ' : '' }}{{ p.owner_receiver }}</b>
            <span class="muted">（{{ p.routing_note }}）</span>
          </p>
          <div class="correction-grid">
            <span v-for="(value, key) in p.correction" :key="key" class="correction-item"><em>{{ key }}</em>：{{ value }}</span>
          </div>
          <div class="supplement-meta muted">
            陆组报来：{{ p.reported_by }} · {{ formatTime(p.reported_at) }}
            <template v-if="p.applied_at"> ｜ 已补入航次材料：{{ p.applied_by || p.owner_receiver }} · {{ formatTime(p.applied_at) }}</template>
          </div>
          <div class="supplement-actions">
            <button
              v-if="p.status !== '已补入'"
              class="btn primary"
              type="button"
              :data-testid="`apply-supplement-btn-${p.id}`"
              @click="applySupplement(p.id)"
            >
              继续处理并补入鉴定
            </button>
            <span v-else class="ok-text">鉴定已写入浮游生物调查航次材料（可在「浮游生物调查」模块核对）</span>
          </div>
        </div>
        <p v-if="!detail.supplements.length" class="empty-state">暂无陆组鉴定更正补件。</p>
      </section>

      <!-- 复核时间线 -->
      <section class="panel" data-testid="handover-timeline">
        <h3>结案后复核时间线</h3>
        <div class="timeline-legend">
          <span class="legend-dot src-on_site"></span>现场登记 / 签收
          <span class="legend-dot src-land"></span>陆上补入鉴定
          <span class="legend-dot src-voyage"></span>船长结案
          <span class="legend-dot src-system"></span>回执文书
        </div>
        <ol class="timeline-list">
          <li v-for="e in detail.timeline" :key="e.id" class="timeline-item" :class="`src-${e.source}`" :data-testid="`timeline-event-${e.type}`">
            <span class="tl-dot"></span>
            <div class="tl-body">
              <div class="tl-head">
                <span class="tl-time">{{ formatTime(e.at) }}</span>
                <span class="tl-source">{{ e.source_label }}</span>
                <strong>{{ e.title }}</strong>
              </div>
              <div v-if="e.detail" class="tl-detail">{{ e.detail }}</div>
              <div class="tl-actor muted">责任 / 操作人：{{ e.actor || '—' }}</div>
            </div>
          </li>
        </ol>
      </section>
      </template>
    </template>

    <!-- 模态：登记航次 -->
    <div v-if="modal === 'voyage'" class="modal-backdrop" data-testid="voyage-create-modal">
      <form class="modal" @submit.prevent="submitVoyage">
        <h3>登记调查航次</h3>
        <label class="create-field"><span>航次编号 *（如 V-27）</span>
          <input v-model="voyageForm['航次编号']" data-testid="voyage-create-code" required placeholder="V-27" />
        </label>
        <label class="create-field"><span>调查海域 *</span>
          <input v-model="voyageForm['调查海域']" data-testid="voyage-create-area" required />
        </label>
        <label class="create-field"><span>起止日期 *</span>
          <input v-model="voyageForm['起止日期']" data-testid="voyage-create-dates" required placeholder="2026-12-01至12-03" />
        </label>
        <label class="create-field"><span>调查目标</span>
          <input v-model="voyageForm['调查目标']" data-testid="voyage-create-goal" />
        </label>
        <label class="create-field"><span>参与人员</span>
          <input v-model="voyageForm['参与人员']" data-testid="voyage-create-crew" />
        </label>
        <label class="create-field"><span>船舶名称</span>
          <input v-model="voyageForm['船舶名称']" data-testid="voyage-create-ship" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="modal = ''">取消</button>
          <button class="btn primary" type="submit" data-testid="voyage-create-submit" :disabled="saving">
            {{ saving ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <!-- 模态：登记样品 -->
    <div v-if="modal === 'sample'" class="modal-backdrop" data-testid="sample-create-modal">
      <form class="modal" @submit.prevent="submitSample">
        <h3>为航次 {{ selectedVoyage }} 登记浮游样品</h3>
        <label class="create-field"><span>样品编号 *（如 net_8；同一编号可在不同航次分别登记）</span>
          <input v-model="sampleForm.sample_code" data-testid="sample-code" required placeholder="net_8" />
        </label>
        <label class="create-field"><span>样品类型</span>
          <input v-model="sampleForm.sample_kind" data-testid="sample-kind" />
        </label>
        <label class="create-field"><span>调查站点 / 站位</span>
          <input v-model="sampleForm.station" data-testid="sample-station" />
        </label>
        <div class="modal-row">
          <label class="create-field"><span>网具型号</span>
            <input v-model="sampleForm.gear" data-testid="sample-gear" />
          </label>
          <label class="create-field"><span>采样深度</span>
            <input v-model="sampleForm.depth" data-testid="sample-depth" />
          </label>
        </div>
        <div class="modal-row">
          <label class="create-field"><span>调查人</span>
            <input v-model="sampleForm.collector" data-testid="sample-collector" />
          </label>
          <label class="create-field"><span>采集时间</span>
            <input v-model="sampleForm.collected_at" type="datetime-local" data-testid="sample-collected-at" />
          </label>
        </div>
        <label class="create-field"><span>备注</span>
          <input v-model="sampleForm.note" data-testid="sample-note" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="modal = ''">取消</button>
          <button class="btn primary" type="submit" data-testid="sample-create-submit" :disabled="saving">
            {{ saving ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <!-- 模态：现场签收 -->
    <div v-if="modal === 'sign'" class="modal-backdrop" data-testid="sign-modal">
      <form class="modal" @submit.prevent="submitSign">
        <h3>样品 {{ signTargetCode }} 现场签收</h3>
        <p class="muted">签收记录是结案计数与补件归属的唯一依据；一件样品只有一次有效签收。</p>
        <label class="create-field"><span>真实接手人 *（后续鉴定补件归此人）</span>
          <input v-model="signForm.receiver" data-testid="sign-receiver" required placeholder="例如：林鉴定" />
        </label>
        <label class="create-field"><span>接手单位</span>
          <input v-model="signForm.receiver_org" data-testid="sign-org" placeholder="例如：陆上浮游鉴定组" />
        </label>
        <div class="modal-row">
          <label class="create-field"><span>现场签收时间</span>
            <input v-model="signForm.signed_at" type="datetime-local" data-testid="sign-time" />
          </label>
          <label class="create-field"><span>签收地点</span>
            <input v-model="signForm.sign_location" data-testid="sign-location" />
          </label>
        </div>
        <label class="create-field"><span>签收备注</span>
          <input v-model="signForm.note" data-testid="sign-note" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="modal = ''">取消</button>
          <button class="btn primary" type="submit" data-testid="confirm-sign" :disabled="saving">
            {{ saving ? '提交中…' : '确认签收' }}
          </button>
        </div>
      </form>
    </div>

    <!-- 模态：船长提交结案 -->
    <div v-if="modal === 'closure'" class="modal-backdrop" data-testid="closure-modal">
      <form class="modal" @submit.prevent="submitClosureForm">
        <h3>船长提交航次结案 · {{ selectedVoyage }}</h3>
        <label class="create-field"><span>船长 / 提交人</span>
          <input v-model="closureForm.captain" data-testid="closure-captain" placeholder="例如：周远航" />
        </label>
        <label class="create-field"><span>结案提交时间</span>
          <input v-model="closureForm.submitted_at" type="datetime-local" data-testid="closure-time" />
        </label>
        <label class="create-field"><span>原提交请求号（回包中断后凭它找回原回执；可保留自动生成值）</span>
          <input v-model="closureForm.request_id" data-testid="closure-request-id" />
        </label>
        <label class="create-field"><span>结案说明</span>
          <input v-model="closureForm.note" data-testid="closure-note" />
        </label>
        <p class="muted">系统将只统计 {{ selectedVoyage }} 名下已签收样品，出具含样品去向与接手人的结案回执。</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="modal = ''">取消</button>
          <button class="btn primary" type="submit" data-testid="closure-submit-confirm" :disabled="saving">
            {{ saving ? '提交中…' : '提交结案并出具回执' }}
          </button>
        </div>
      </form>
    </div>

    <!-- 模态：鉴定更正补件 -->
    <div v-if="modal === 'supplement'" class="modal-backdrop" data-testid="supplement-modal">
      <form class="modal modal-wide" @submit.prevent="submitSupplement">
        <h3>报来鉴定更正补件（样品 {{ supplementForm.sample_code }}）</h3>
        <p class="muted">补件绑定该样品的现场签收单，自动归属签收记录上的真实接手人。</p>
        <div class="modal-row">
          <label class="create-field"><span>陆组报告人</span>
            <input v-model="supplementForm.reported_by" data-testid="supplement-reporter" />
          </label>
          <label class="create-field"><span>报来时间</span>
            <input v-model="supplementForm.reported_at" type="datetime-local" data-testid="supplement-time" />
          </label>
        </div>
        <label class="create-field"><span>更正后优势物种</span>
          <input v-model="supplementForm.species" data-testid="supplement-species" placeholder="例如：中华哲水蚤" />
        </label>
        <label class="create-field"><span>个体密度</span>
          <input v-model="supplementForm.density" data-testid="supplement-density" placeholder="例如：126ind/m³" />
        </label>
        <label class="create-field"><span>鉴定结论</span>
          <input v-model="supplementForm.conclusion" data-testid="supplement-conclusion" />
        </label>
        <label class="create-field"><span>更正说明</span>
          <textarea v-model="supplementForm.note" rows="3" data-testid="supplement-note"></textarea>
        </label>
        <label class="create-field"><span>补件请求号（幂等，中断重发沿用）</span>
          <input v-model="supplementForm.request_id" data-testid="supplement-request-id" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="modal = ''">取消</button>
          <button class="btn primary" type="submit" data-testid="supplement-submit" :disabled="saving">
            {{ saving ? '提交中…' : '报来补件' }}
          </button>
        </div>
      </form>
    </div>

    <!-- 模态：重发回执 -->
    <div v-if="modal === 'reissue'" class="modal-backdrop" data-testid="reissue-modal">
      <form class="modal" @submit.prevent="submitReissue">
        <h3>重新发出交接回执（{{ reissueTarget?.receipt_no }}）</h3>
        <label class="create-field"><span>重发原因</span>
          <textarea v-model="reissueForm.reason" rows="3" data-testid="reissue-reason"></textarea>
        </label>
        <label class="create-field"><span>重发请求号（幂等）</span>
          <input v-model="reissueForm.request_id" data-testid="reissue-request-id" />
        </label>
        <p class="muted">重发只生成新回执文书，样品份数与计数仍来自唯一签收记录。</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="modal = ''">取消</button>
          <button class="btn primary" type="submit" data-testid="reissue-submit" :disabled="saving">确认重新发出</button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>交接补件处理 · 数据持久化于后端工作台库</span>
      <span v-if="selectedVoyage">当前航次：{{ selectedVoyage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { createEntry } from '@/api/backend-service'
import {
  handoverApi,
  formatTime,
  makeRequestId,
  nowLocalInput,
  type ClosureReceipt,
  type HandoverSample,
  type Supplement,
  type VoyageDetail,
  type VoyageHandoverItem,
} from '@/api/handover'

type ModalKind = '' | 'voyage' | 'sample' | 'sign' | 'closure' | 'supplement' | 'reissue'

const route = useRoute()
const router = useRouter()

const voyages = ref<VoyageHandoverItem[]>([])
const selectedVoyage = ref<string>(String(route.params.voyageNo ?? route.query.voyage ?? ''))
const detail = ref<VoyageDetail | null>(null)
const loading = ref(false)
const saving = ref(false)
const errorMessage = ref('')
const successMessage = ref('')

const modal = ref<ModalKind>('')
const queryRequestId = ref('')
const queryResult = ref<ClosureReceipt | null>(null)
const interrupted = ref<{ requestId: string; body: Record<string, unknown> } | null>(null)

const voyageForm = reactive<Record<string, string>>({
  航次编号: '', 调查海域: '', 起止日期: '', 调查目标: '', 参与人员: '', 船舶名称: '',
})
const sampleForm = reactive({
  sample_code: '', sample_kind: '浮游生物', station: '', gear: 'WP2-200μm',
  depth: '0-200m', collector: '', collected_at: nowLocalInput(), note: '',
})
const signForm = reactive({ receiver: '', receiver_org: '', signed_at: nowLocalInput(), sign_location: '', note: '' })
const signTargetId = ref<number | null>(null)
const signTargetCode = ref('')
const closureForm = reactive({ captain: '船长', submitted_at: nowLocalInput(), request_id: '', note: '' })
const supplementForm = reactive({
  sample_code: '', reported_by: '陆组鉴定组', reported_at: nowLocalInput(),
  species: '', density: '', conclusion: '', note: '', request_id: '',
})
const reissueForm = reactive({ reason: '回包中断或回执遗失，重新发出交接回执', request_id: '' })
const reissueTarget = ref<ClosureReceipt | null>(null)

const summary = computed(() => detail.value?.summary ?? {
  registered_samples: 0, signed_samples: 0, unsigned_samples: 0, pending_identification: 0,
  identified_samples: 0, supplements: 0, supplements_applied: 0, closure_count: 0,
  receipt_count: 0, unique_sign_records: 0, latest_receipt_no: null,
  latest_request_id: null, closed: false,
})

const voyageStatusText = computed(() => {
  const status = detail.value?.voyage?.['status'] ?? detail.value?.voyage?.['航次状态']
  return status ? String(status) : '航次档案未登记'
})
const voyageStatusClass = computed(() => {
  const text = voyageStatusText.value
  if (text === '已完成') return 'tag-done'
  if (text === '执行中') return 'tag-running'
  if (text === '已确认') return 'tag-confirmed'
  return 'tag-planning'
})

function lastRequestKey(voyage: string): string {
  return `handover:lastClosureRequest:${voyage}`
}

function errText(error: unknown): string {
  return error instanceof Error ? error.message : '操作失败，请重试'
}

function isNetworkFailure(error: unknown): boolean {
  const text = errText(error)
  return text.includes('接口请求失败') || text.includes('Failed to fetch') || text.includes('NetworkError')
}

async function loadVoyages(): Promise<void> {
  const res = await handoverApi.listVoyages()
  voyages.value = res.items
}

async function loadDetail(): Promise<void> {
  if (!selectedVoyage.value) {
    detail.value = null
    return
  }
  loading.value = true
  errorMessage.value = ''
  try {
    detail.value = await handoverApi.voyageDetail(selectedVoyage.value)
    const cached = localStorage.getItem(lastRequestKey(selectedVoyage.value))
    if (cached && !queryRequestId.value) queryRequestId.value = cached
  } catch (error) {
    detail.value = null
    errorMessage.value = errText(error)
  } finally {
    loading.value = false
  }
}

async function refreshAll(): Promise<void> {
  await loadVoyages()
  await loadDetail()
}

function selectVoyage(code: string): void {
  if (code === selectedVoyage.value && detail.value) return
  void router.push({ name: 'handover-voyage', params: { voyageNo: code } })
}

function fillQuery(requestId: string): void {
  queryRequestId.value = requestId
  void queryRequest(requestId)
}

async function queryRequest(requestId: string): Promise<void> {
  const id = (requestId || '').trim()
  if (!id) {
    errorMessage.value = '请输入原提交请求号'
    return
  }
  errorMessage.value = ''
  try {
    const res = await handoverApi.closureByRequest(id)
    if (!res.ok || !res.receipt) {
      queryResult.value = null
      errorMessage.value = res.message || `未查询到请求 ${id} 对应的结案提交`
      return
    }
    queryResult.value = res.receipt
    successMessage.value = `已从回执 ${res.receipt.receipt_no} 查到原提交请求 ${id}`
    document.getElementById(`receipt-card-${res.receipt.id}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  } catch (error) {
    errorMessage.value = errText(error)
  }
}

function scrollToReceipt(id: number): void {
  document.getElementById(`receipt-card-${id}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' })
}

function openVoyageCreate(): void {
  Object.keys(voyageForm).forEach((key) => { voyageForm[key] = '' })
  modal.value = 'voyage'
  errorMessage.value = ''
}

async function submitVoyage(): Promise<void> {
  saving.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry('research_voyage', { ...voyageForm })
    if (!result.ok) throw new Error(result.message)
    successMessage.value = result.message
    modal.value = ''
    await loadVoyages()
    const code = voyageForm['航次编号'].trim()
    if (code) selectVoyage(code)
  } catch (error) {
    errorMessage.value = errText(error)
  } finally {
    saving.value = false
  }
}

function openSampleCreate(): void {
  sampleForm.sample_code = ''
  sampleForm.sample_kind = '浮游生物'
  sampleForm.station = ''
  sampleForm.gear = 'WP2-200μm'
  sampleForm.depth = '0-200m'
  sampleForm.collector = ''
  sampleForm.collected_at = nowLocalInput()
  sampleForm.note = ''
  modal.value = 'sample'
  errorMessage.value = ''
}

async function submitSample(): Promise<void> {
  saving.value = true
  errorMessage.value = ''
  try {
    const res = await handoverApi.registerSample({
      voyage_no: selectedVoyage.value,
      sample_code: sampleForm.sample_code,
      sample_kind: sampleForm.sample_kind,
      station: sampleForm.station,
      gear: sampleForm.gear,
      depth: sampleForm.depth,
      collector: sampleForm.collector,
      collected_at: sampleForm.collected_at,
      note: sampleForm.note,
    })
    if (!res.ok) throw new Error(res.message)
    successMessage.value = res.message
    modal.value = ''
    await refreshAll()
  } catch (error) {
    errorMessage.value = errText(error)
  } finally {
    saving.value = false
  }
}

function openSign(sample: HandoverSample): void {
  signTargetId.value = sample.id
  signTargetCode.value = sample.sample_code
  signForm.receiver = ''
  signForm.receiver_org = ''
  signForm.signed_at = nowLocalInput()
  signForm.sign_location = `${selectedVoyage.value} 船端交接`
  signForm.note = ''
  modal.value = 'sign'
  errorMessage.value = ''
}

async function submitSign(): Promise<void> {
  if (signTargetId.value == null) return
  saving.value = true
  errorMessage.value = ''
  try {
    const res = await handoverApi.signSample(signTargetId.value, {
      receiver: signForm.receiver,
      receiver_org: signForm.receiver_org,
      signed_at: signForm.signed_at,
      sign_location: signForm.sign_location,
      note: signForm.note,
    })
    if (!res.ok) throw new Error(res.message)
    successMessage.value = res.message
    modal.value = ''
    await refreshAll()
  } catch (error) {
    errorMessage.value = errText(error)
  } finally {
    saving.value = false
  }
}

function openClosure(): void {
  closureForm.captain = detail.value?.voyage?.['参与人员'] ? String(detail.value.voyage['参与人员']).split(',')[0] : '船长'
  closureForm.submitted_at = nowLocalInput()
  closureForm.request_id = makeRequestId('CLOSE', selectedVoyage.value)
  closureForm.note = ''
  interrupted.value = null
  modal.value = 'closure'
  errorMessage.value = ''
}

async function doSubmitClosure(body: Record<string, unknown>): Promise<void> {
  saving.value = true
  errorMessage.value = ''
  try {
    const res = await handoverApi.submitClosure(body)
    if (!res.ok) throw new Error(res.message)
    successMessage.value = res.message
    interrupted.value = null
    modal.value = ''
    const requestId = String(body.request_id)
    localStorage.setItem(lastRequestKey(selectedVoyage.value), requestId)
    queryRequestId.value = requestId
    queryResult.value = res.receipt
    await refreshAll()
    document.getElementById(`receipt-card-${res.receipt.id}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  } catch (error) {
    if (isNetworkFailure(error)) {
      interrupted.value = { requestId: String(body.request_id), body }
      modal.value = ''
      errorMessage.value = '结案请求已发出但未收到回包（回包中断）。请查询原提交请求或用同一请求号重试，系统幂等不会重复计样。'
      localStorage.setItem(lastRequestKey(selectedVoyage.value), String(body.request_id))
      await loadVoyages()
    } else {
      errorMessage.value = errText(error)
    }
  } finally {
    saving.value = false
  }
}

function submitClosureForm(): void {
  void doSubmitClosure({
    voyage_no: selectedVoyage.value,
    captain: closureForm.captain,
    submitted_at: closureForm.submitted_at,
    request_id: closureForm.request_id || makeRequestId('CLOSE', selectedVoyage.value),
    note: closureForm.note,
  })
}

function retryClosure(): void {
  if (!interrupted.value) return
  void doSubmitClosure({ ...interrupted.value.body })
}

function openSupplement(sampleCode: string): void {
  supplementForm.sample_code = sampleCode
  supplementForm.reported_by = '陆组鉴定组'
  supplementForm.reported_at = nowLocalInput()
  supplementForm.species = ''
  supplementForm.density = ''
  supplementForm.conclusion = ''
  supplementForm.note = ''
  supplementForm.request_id = makeRequestId('SUP', `${selectedVoyage.value}-${sampleCode}`)
  modal.value = 'supplement'
  errorMessage.value = ''
}

async function submitSupplement(): Promise<void> {
  const correction: Record<string, string> = {}
  if (supplementForm.species.trim()) correction['优势物种'] = supplementForm.species.trim()
  if (supplementForm.density.trim()) correction['个体密度'] = supplementForm.density.trim()
  if (supplementForm.conclusion.trim()) correction['鉴定结论'] = supplementForm.conclusion.trim()
  if (supplementForm.note.trim()) correction['更正说明'] = supplementForm.note.trim()
  if (!Object.keys(correction).length) {
    errorMessage.value = '请至少填写一项鉴定更正内容（优势物种 / 个体密度 / 鉴定结论 / 更正说明）'
    return
  }
  saving.value = true
  errorMessage.value = ''
  try {
    const res = await handoverApi.reportSupplement({
      voyage_no: selectedVoyage.value,
      sample_code: supplementForm.sample_code,
      request_id: supplementForm.request_id || makeRequestId('SUP', supplementForm.sample_code),
      reported_by: supplementForm.reported_by,
      reported_at: supplementForm.reported_at,
      correction,
    })
    if (!res.ok) throw new Error(res.message)
    successMessage.value = res.message
    modal.value = ''
    await refreshAll()
  } catch (error) {
    errorMessage.value = errText(error)
  } finally {
    saving.value = false
  }
}

function openReissue(receipt: ClosureReceipt): void {
  reissueTarget.value = receipt
  reissueForm.reason = '回包中断或回执遗失，重新发出交接回执'
  reissueForm.request_id = makeRequestId('REISSUE', `${selectedVoyage.value}-${receipt.id}`)
  modal.value = 'reissue'
  errorMessage.value = ''
}

async function submitReissue(): Promise<void> {
  if (reissueTarget.value == null) return
  saving.value = true
  errorMessage.value = ''
  try {
    const res = await handoverApi.reissueReceipt(reissueTarget.value.id, {
      request_id: reissueForm.request_id || makeRequestId('REISSUE', selectedVoyage.value),
      reason: reissueForm.reason,
      operator: detail.value?.voyage?.['参与人员'] ? String(detail.value.voyage['参与人员']).split(',')[0] : '船长',
    })
    if (!res.ok) throw new Error(res.message)
    successMessage.value = res.message
    modal.value = ''
    await refreshAll()
  } catch (error) {
    errorMessage.value = errText(error)
  } finally {
    saving.value = false
  }
}

function pendingSupplement(sample: HandoverSample): Supplement | null {
  return detail.value?.supplements.find((p) => p.sample_id === sample.id && p.status !== '已补入') ?? null
}

async function applySupplement(supplementId: number): Promise<void> {
  errorMessage.value = ''
  try {
    const res = await handoverApi.applySupplement(supplementId, {})
    if (!res.ok) throw new Error(res.message)
    successMessage.value = res.message
    await refreshAll()
  } catch (error) {
    errorMessage.value = errText(error)
  }
}

function identificationClass(sample: HandoverSample): string {
  const status = sample.identification?.status || '未鉴定'
  if (status === '已补入') return 'id-done'
  if (status === '更正待补入') return 'id-pending'
  return 'id-none'
}

onMounted(async () => {
  await loadVoyages()
  if (!selectedVoyage.value && voyages.value.length) {
    // 无路由参数时默认选中第一个有交接活动的航次，否则停留在总览引导。
    const active = voyages.value.find((v) => v.handover.registered_samples > 0) ?? voyages.value[0]
    if (active && active.handover.registered_samples > 0) {
      selectedVoyage.value = active.voyage_no
    }
  }
  await loadDetail()
})
</script>

<style scoped>
.handover-alert { display: block; margin: 8px 0; padding: 8px 12px; border-radius: 6px; font-size: 13px; }
.success-text { color: #166534; background: #e9f7ee; border: 1px solid #bfe3cb; }
.voyage-selector { display: flex; flex-wrap: wrap; gap: 10px; margin: 12px 0 16px; }
.voyage-chip {
  text-align: left; background: #fff; border: 1px solid var(--border); border-radius: 10px;
  padding: 10px 14px; cursor: pointer; min-width: 168px; display: flex; flex-direction: column; gap: 4px;
  transition: border-color .15s, box-shadow .15s;
}
.voyage-chip:hover { border-color: var(--brand); }
.voyage-chip.active { border-color: var(--brand); box-shadow: 0 0 0 2px color-mix(in srgb, var(--brand) 18%, transparent); }
.voyage-chip strong { font-size: 15px; color: #173c32; }
.chip-ship { font-size: 12px; color: var(--muted); }
.chip-badges { display: flex; gap: 6px; flex-wrap: wrap; }
.chip-badges em { font-style: normal; font-size: 11px; padding: 1px 7px; border-radius: 10px; background: #eef2f0; color: #50665e; }
.chip-badges .chip-warn { background: #fdf0dd; color: #b45309; }
.chip-badges .chip-ok { background: #e3f4e8; color: #166534; }
.guide-panel, .panel {
  background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 16px; margin-bottom: 16px;
}
.guide-panel h3, .panel h3 { margin: 0 0 12px; font-size: 15px; color: #173c32; }
.guide-steps { margin: 0 0 14px; padding-left: 20px; font-size: 13px; line-height: 1.9; color: #334155; }
.guide-steps code, .receipt-meta code, .interrupt-text code, .query-result code {
  background: #eef4f1; padding: 1px 5px; border-radius: 4px; font-size: 12px; color: #175849;
}
.interrupt-bar {
  display: flex; align-items: center; gap: 12px; flex-wrap: wrap;
  background: #fff7ed; border: 1px solid #fdba74; border-radius: 10px; padding: 12px 16px; margin-bottom: 16px;
}
.interrupt-icon { font-size: 20px; }
.interrupt-text { flex: 1; min-width: 260px; font-size: 13px; color: #9a3412; }
.interrupt-actions { display: flex; gap: 8px; }
.voyage-head-card {
  background: linear-gradient(135deg, #eef6f1 0%, #f7fbf8 100%);
  border: 1px solid #cfe0d6; border-radius: 10px; padding: 16px; margin-bottom: 16px;
  display: flex; gap: 18px; align-items: stretch; flex-wrap: wrap;
}
.voyage-head-main { flex: 1; min-width: 260px; }
.voyage-head-main h3 { margin: 0 0 6px; font-size: 20px; color: #173c32; display: flex; align-items: center; gap: 10px; }
.voyage-head-main p { margin: 3px 0; font-size: 13px; }
.handover-stats { flex: 2; min-width: 420px; margin: 0; }
.handover-stats .stat-card { background: rgba(255,255,255,.85); }
.status-tag, .kind-tag, .round-tag, .sign-tag, .id-badge, .count-badge {
  display: inline-block; font-size: 11px; padding: 2px 9px; border-radius: 11px; white-space: nowrap;
}
.status-tag.tag-done { background: #e3f4e8; color: #166534; }
.status-tag.tag-running { background: #e3edfb; color: #1d4ed8; }
.status-tag.tag-confirmed { background: #eef2ff; color: #4338ca; }
.status-tag.tag-planning { background: #f1f5f9; color: #475569; }
.action-bar { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; margin-bottom: 16px; }
.request-query { display: flex; gap: 8px; flex: 1; min-width: 300px; }
.request-query input { flex: 1; border: 1px solid var(--border); border-radius: 6px; padding: 7px 10px; font-size: 13px; }
.query-result {
  background: #f0f7ff; border: 1px solid #b9d7f5; border-radius: 10px; padding: 12px 16px; margin-bottom: 16px; font-size: 13px;
}
.query-result-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; }
.query-line { display: inline-block; margin: 2px 6px 2px 0; background: #fff; border: 1px solid #cfe0f5; border-radius: 6px; padding: 1px 8px; }
.pending-panel { border-left: 4px solid #d97706; }
.pending-list { margin: 0; padding-left: 18px; font-size: 13px; line-height: 2; }
.pending-code { font-weight: 700; background: #fef3c7; color: #92400e; border-radius: 5px; padding: 1px 7px; margin-right: 6px; }
.owner-name { color: #b45309; }
.receipt-card { border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; margin-bottom: 14px; background: #fcfdfd; }
.receipt-card.kind-reissue { border-style: dashed; border-color: #9fc3b2; background: #f7fbf9; }
.receipt-card.highlighted { box-shadow: 0 0 0 2px var(--brand); }
.receipt-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; flex-wrap: wrap; }
.receipt-title { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.receipt-no { font-size: 16px; color: #173c32; letter-spacing: .3px; }
.kind-tag.tag-closure { background: #dce9cc; color: #163e32; font-weight: 700; }
.kind-tag.tag-reissue { background: #e0f2fe; color: #075985; }
.round-tag { background: #f1f5f9; color: #475569; }
.receipt-actions { display: flex; gap: 12px; }
.receipt-meta { display: flex; flex-wrap: wrap; gap: 6px 18px; font-size: 12px; color: var(--muted); margin: 8px 0; }
.receipt-counts { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 10px; font-size: 13px; }
.receipt-counts span { background: #f1f5f4; border-radius: 6px; padding: 4px 10px; }
.receipt-counts .count-ok { background: #e3f4e8; color: #166534; }
.receipt-counts .count-warn { background: #fdf0dd; color: #b45309; }
.receipt-lines { font-size: 12px; }
tr.row-not-counted { color: var(--muted); background: #fafafa; }
.count-badge.yes { background: #e3f4e8; color: #166534; font-weight: 700; }
.count-badge.no { background: #f1f5f9; color: #64748b; }
.cross-excluded { margin-top: 10px; background: #fef2f2; border: 1px solid #fecaca; border-radius: 8px; padding: 10px 12px; font-size: 12px; color: #991b1b; }
.cross-excluded ul { margin: 6px 0 0; padding-left: 18px; line-height: 1.8; }
.receipt-reason { font-size: 12px; color: var(--muted); margin: 8px 0 0; }
.cross-warn { display: block; margin-top: 4px; font-size: 11px; color: #b45309; background: #fef3c7; border-radius: 4px; padding: 1px 6px; width: fit-content; }
.sign-tag { background: #e3f4e8; color: #166534; font-weight: 700; }
.id-badge.id-done { background: #e3f4e8; color: #166534; }
.id-badge.id-pending { background: #fdf0dd; color: #b45309; }
.id-badge.id-none { background: #f1f5f9; color: #64748b; }
.sample-actions { flex-wrap: wrap; }
.apply-link { font-weight: 700; }
.supplement-card { border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; margin-bottom: 12px; background: #fcfdfd; }
.supplement-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; font-size: 13px; margin-bottom: 6px; }
.supplement-routing { font-size: 13px; margin: 4px 0 8px; }
.correction-grid { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 8px; }
.correction-item { background: #eef6f1; border-radius: 6px; padding: 3px 9px; font-size: 12px; }
.correction-item em { color: var(--muted); font-style: normal; margin-right: 4px; }
.supplement-meta { font-size: 12px; }
.supplement-actions { margin-top: 10px; }
.timeline-legend { display: flex; gap: 14px; flex-wrap: wrap; font-size: 12px; color: var(--muted); margin-bottom: 12px; }
.legend-dot, .tl-dot { width: 10px; height: 10px; border-radius: 50%; display: inline-block; }
.legend-dot { margin-right: 4px; }
.src-on_site .tl-dot, .legend-dot.src-on_site { background: #2563eb; }
.src-land .tl-dot, .legend-dot.src-land { background: #d97706; }
.src-voyage .tl-dot, .legend-dot.src-voyage { background: #7c3aed; }
.src-system .tl-dot, .legend-dot.src-system { background: #0f766e; }
.timeline-list { list-style: none; margin: 0; padding: 0; }
.timeline-item { position: relative; display: flex; gap: 12px; padding: 0 0 14px 4px; }
.timeline-item::before { content: ''; position: absolute; left: 9px; top: 14px; bottom: -2px; width: 2px; background: #e2e8f0; }
.timeline-item:last-child::before { display: none; }
.tl-dot { margin-top: 4px; flex-shrink: 0; z-index: 1; box-shadow: 0 0 0 3px #fff; }
.tl-body { flex: 1; background: #f8faf9; border: 1px solid #e6ece9; border-radius: 8px; padding: 8px 12px; }
.tl-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 13px; }
.tl-time { font-variant-numeric: tabular-nums; color: #334155; font-weight: 700; }
.tl-source { font-size: 11px; padding: 1px 8px; border-radius: 10px; background: #eef2f0; color: #50665e; }
.src-land .tl-source { background: #fdf0dd; color: #b45309; }
.src-on_site .tl-source { background: #e3edfb; color: #1d4ed8; }
.src-voyage .tl-source { background: #f0e9fd; color: #6d28d9; }
.tl-detail { font-size: 12px; color: #475569; margin-top: 3px; }
.tl-actor { font-size: 11px; margin-top: 3px; }
.muted { color: var(--muted); font-size: 12px; }
.ok-text { color: #166534; font-weight: 700; }
.warn-text { color: #b45309; font-weight: 700; }
.modal-wide { width: min(640px, 100%); }
.modal-row { display: flex; gap: 12px; }
.modal-row .create-field { flex: 1; }
.create-field textarea { width: 100%; border: 1px solid var(--border); border-radius: 6px; padding: 8px; font: inherit; }
@media (max-width: 900px) {
  .voyage-head-card { flex-direction: column; }
  .handover-stats { min-width: 0; }
  .modal-row { flex-direction: column; gap: 0; }
}
</style>
