import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'
import HandoverView from '@/views/HandoverView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    { path: '/handover', name: 'handover', component: HandoverView },
    { path: '/handover/voyage/:voyageNo', name: 'handover-voyage', component: HandoverView },
    // 模块风格的备用入口，统一收敛到交接补件处理台。
    { path: '/handover_supplement', name: 'handover-supplement-underline', component: HandoverView },
    { path: '/handover-supplement', redirect: '/handover' },
    { path: '/sample_handover', redirect: '/handover' },
    { path: '/voyage_handover', redirect: '/handover' },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
