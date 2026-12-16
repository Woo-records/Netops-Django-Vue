/* 网络用户统一视图 - Vue 3 应用
 * 使用 Vue 3 全局构建 + Element Plus + ECharts CDN，无需构建工具
 */
const { createApp, ref, reactive, computed, onMounted, onUnmounted, onActivated, nextTick, watch, h, resolveComponent } = Vue;
const { ElMessage, ElMessageBox } = ElementPlus;

/* 解析 Element Plus 组件：el('el-table') 会被当作原生标签，
 * 必须用 resolveComponent 才能引用全局注册的 el-* 组件。 */
function el(name, props, children) {
  const comp = resolveComponent(name);
  if (props == null) return h(comp);
  return h(comp, props, children);
}

/* ---------------- API 封装 ---------------- */
const API_BASE = '';
function getToken() { return localStorage.getItem('nud_token') || ''; }
function setToken(t) { localStorage.setItem('nud_token', t); }
function clearToken() { localStorage.removeItem('nud_token'); }

async function api(path, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  if (!(opts.body instanceof FormData)) headers['Content-Type'] = 'application/json';
  const token = getToken();
  if (token) headers['Authorization'] = `Bearer ${token}`;
  const res = await fetch(API_BASE + path, { ...opts, headers });
  if (res.status === 401) {
    clearToken();
    location.reload();
    throw new Error('未授权');
  }
  if (!res.ok) {
    let msg = `请求失败 (${res.status})`;
    try { const j = await res.json(); msg = j.detail || msg; } catch (e) {}
    throw new Error(msg);
  }
  return res.json();
}

/* ---------------- 工具函数 ---------------- */
function fmtTime(v) {
  if (!v) return '-';
  return dayjs(v).format('YYYY-MM-DD HH:mm:ss');
}
function fmtDuration(sec) {
  if (sec == null) return '-';
  if (sec < 60) return `${sec}秒`;
  if (sec < 3600) return `${Math.floor(sec/60)}分${sec%60}秒`;
  const h = Math.floor(sec/3600), m = Math.floor((sec%3600)/60);
  return `${h}时${m}分`;
}
function fmtBytes(b) {
  if (b == null) return '-';
  if (b < 1024) return `${b} B`;
  if (b < 1024*1024) return `${(b/1024).toFixed(1)} KB`;
  if (b < 1024*1024*1024) return `${(b/1024/1024).toFixed(1)} MB`;
  return `${(b/1024/1024/1024).toFixed(2)} GB`;
}
const SYSTEM_TYPE_LABEL = { ac: '深信服AC', aruba_mm: 'Aruba MM', atrust: '深信服aTrust' };

/* ---------------- 登录页 ---------------- */
const LoginView = {
  emits: ['logged-in'],
  setup(props, { emit }) {
    const form = reactive({ username: "", password: "" });
    const loading = ref(false);
    const err = ref('');
    async function submit() {
      if (!form.username || !form.password) { err.value = '请填写用户名和密码'; return; }
      loading.value = true; err.value = '';
      try {
        const r = await api('/api/auth/login', {
          method: 'POST',
          body: JSON.stringify({ username: form.username, password: form.password }),
        });
        setToken(r.access_token);
        emit('logged-in');
      } catch (e) {
        err.value = e.message || '登录失败';
      } finally {
        loading.value = false;
      }
    }
    return () => h('div', { class: 'login-wrap' }, [
      h('div', { class: 'login-card' }, [
        h('h2', null, '网络用户统一视图'),
        h('div', { class: 'sub' }, 'AC / Aruba MM / aTrust 用户数据整合'),
        h('div', { class: 'field' }, [
          h('label', null, '用户名'),
          h('input', { value: form.username, onInput: e => form.username = e.target.value,
                       onKeyup: e => e.key === 'Enter' && submit() }),
        ]),
        h('div', { class: 'field' }, [
          h('label', null, '密码'),
          h('input', { type: 'password', value: form.password,
                       onInput: e => form.password = e.target.value,
                       onKeyup: e => e.key === 'Enter' && submit() }),
        ]),
        h('button', { class: 'btn-login', disabled: loading.value, onClick: submit },
          loading.value ? '登录中...' : '登 录'),
        h('div', { class: 'tip' }, err.value),
      ]),
    ]);
  },
};

/* ---------------- 总览视图 ---------------- */
const OverviewView = {
  props: { onGotoSystem: Function },
  setup(props) {
    const loading = ref(false);
    const data = ref(null);
    const trendHours = ref(24);
    const trendData = ref([]);
    const chartRef = ref(null);
    let chart = null;
    let autoTimer = null;

    // ---- 可拖拽模块排序（localStorage 持久化）----
    const CARD_DEFS = [
      { key: 'systems', label: '系统总数', render: d => (d?.systems || []).length + ' 个' },
      { key: 'sessions', label: '总在线会话', render: d => d?.total_online_sessions ?? '-' },
      { key: 'unique', label: '去重在线用户', render: d => d?.unique_online_users ?? '-' },
      { key: 'latest', label: '最近采集时间', render: d =>
        d?.latest_collect_at ? fmtTime(d.latest_collect_at) : '-', small: true },
    ];
    const LS_KEY = 'overview-card-order';
    const cardOrder = ref((() => {
      try {
        const saved = JSON.parse(localStorage.getItem(LS_KEY) || '[]');
        const keys = CARD_DEFS.map(c => c.key);
        // 保存的顺序合法（含全部 key 且无重复）才采用
        if (Array.isArray(saved) && saved.length === keys.length && keys.every(k => saved.includes(k))) {
          return saved;
        }
      } catch (e) {}
      return CARD_DEFS.map(c => c.key);
    })());
    function saveOrder() { localStorage.setItem(LS_KEY, JSON.stringify(cardOrder.value)); }
    let dragKey = null;
    function onDragStart(key) { dragKey = key; }
    function onDrop(key) {
      if (!dragKey || dragKey === key) return;
      const arr = cardOrder.value.slice();
      arr.splice(arr.indexOf(dragKey), 1);
      arr.splice(arr.indexOf(key), 0, dragKey);
      cardOrder.value = arr;
      saveOrder();
      dragKey = null;
    }

    async function load() {
      loading.value = true;
      try {
        data.value = await api('/api/overview');
        await loadTrend();
      } finally { loading.value = false; }
    }
    async function loadTrend() {
      const r = await api(`/api/overview/trend?hours=${trendHours.value}`);
      trendData.value = r;
      await nextTick();
      renderChart();
    }
    function renderChart() {
      if (!chartRef.value) return;
      if (!chart) chart = echarts.init(chartRef.value);
      const labels = trendData.value.map(p => dayjs(p.ts).format('MM-DD HH:mm'));
      const totals = trendData.value.map(p => p.total);
      chart.setOption({
        grid: { left: 50, right: 20, top: 30, bottom: 40 },
        tooltip: { trigger: 'axis' },
        xAxis: { type: 'category', data: labels, axisLabel: { fontSize: 11 } },
        yAxis: { type: 'value', name: '在线会话数', axisLabel: { fontSize: 11 } },
        series: [{
          name: '在线会话数', type: 'line', smooth: true, data: totals,
          areaStyle: { color: 'rgba(22,93,255,0.15)' },
          lineStyle: { color: '#165dff', width: 2 },
          itemStyle: { color: '#165dff' },
        }],
      });
      chart.resize();
    }
    onMounted(() => {
      load();
      // 每 5 分钟（与采集周期一致）自动刷新
      autoTimer = setInterval(load, 5 * 60 * 1000);
    });
    onUnmounted(() => { if (autoTimer) clearInterval(autoTimer); });
    watch(trendHours, loadTrend);
    return () => h('div', null, [
      h('div', { class: 'toolbar', style: 'margin-bottom:8px;' }, [
        h('span', { style: 'font-size:12px;color:#86909c;' },
          '每 5 分钟自动刷新（与采集周期同步）' + (loading.value ? ' · 刷新中...' : '')),
        h('div', { class: 'spacer' }),
        el('el-button', { size: 'small', type: 'primary', plain: true, loading: loading.value, onClick: load }, '立即刷新'),
      ]),
      h('div', { class: 'stat-grid' },
        cardOrder.value.map(key => {
          const def = CARD_DEFS.find(c => c.key === key);
          return h('div', {
            class: 'stat-card', draggable: true,
            title: '可拖拽调整顺序',
            style: 'cursor:grab;',
            onDragstart: () => onDragStart(key),
            onDragover: e => e.preventDefault(),
            onDrop: () => onDrop(key),
          }, [
            h('div', { class: 'label' }, def.label),
            h('div', { class: 'value', style: def.small ? 'font-size:14px;line-height:32px;' : '' }, def.render(data.value)),
          ]);
        })
      ),
      h('div', { class: 'card' }, [
        h('div', { class: 'card-title' }, [
          h('span', null, '在线趋势'),
          h('span', { class: 'sub' }, [
            h('select', {
              value: trendHours.value,
              onChange: e => trendHours.value = +e.target.value,
              style: 'font-size:12px;height:24px;border:1px solid #c9cdd4;border-radius:3px;padding:0 4px;',
            }, [
              h('option', { value: 6 }, '近6小时'),
              h('option', { value: 24 }, '近24小时'),
              h('option', { value: 72 }, '近3天'),
              h('option', { value: 168 }, '近7天'),
            ]),
          ]),
        ]),
        h('div', { ref: chartRef, class: 'chart-container' }),
      ]),
      h('div', { class: 'card' }, [
        h('div', { class: 'card-title' }, [
          h('span', null, '各系统状态'),
          h('span', { class: 'sub' }, '点击卡片跳转到对应系统详情'),
          h('span', { class: 'sub', onClick: load, style: 'cursor:pointer;color:#165dff;' }, '刷新'),
        ]),
        h('div', { class: 'sys-grid' }, (data.value?.systems || []).map(s => h('div', {
          class: `sys-card type-${s.type} clickable`,
          style: 'cursor:pointer;',
          title: '点击跳转到 ' + s.name,
          onClick: () => props.onGotoSystem && props.onGotoSystem(s.id),
        }, [
          h('div', { class: 'name' }, [
            h('span', null, s.name),
            h('span', { class: 'type-tag' }, SYSTEM_TYPE_LABEL[s.type] || s.type),
          ]),
          h('div', { class: 'row' }, [
            h('span', null, '在线用户'),
            h('span', { class: 'num' }, s.online_count),
          ]),
          h('div', { class: 'row' }, [
            h('span', null, '最近采集'),
            h('span', { class: s.last_collect_success === false ? 'err' : (s.last_collect_success ? 'ok' : 'muted') },
              s.last_collect_at ? fmtTime(s.last_collect_at) : '尚未采集'),
          ]),
          s.last_error ? h('div', { class: 'row err', style: 'font-size:12px;' },
            '错误: ' + s.last_error.substring(0, 60)) : null,
        ]))),
      ]),
    ]);
  },
};

/* ---------------- 系统视图（含网络数据查询） ---------------- */
const SystemsView = {
  props: { initialSystemId: Number },
  setup(props) {
    const systems = ref([]);
    const sysTotal = ref(0);
    const sysPage = ref(1);
    const sysPageSize = ref(10);
    const selected = ref(null);
    const users = ref([]);
    const usersTotal = ref(0);
    const userPage = ref(1);
    const userPageSize = ref(50);
    const userQ = ref('');
    const loadingUsers = ref(false);

    // 编辑弹窗（重命名 + 配置地址）
    const editVisible = ref(false);
    const editForm = reactive({ id: null, name: '', base_url: '', username: '' });

    const curSystem = computed(() =>
      systems.value.find(s => s.id === selected.value) || null);

    // ---- 系统列表拖拽排序（localStorage 持久化）----
    const SYS_ORDER_KEY = 'systems-order';
    const sysOrder = ref((() => {
      try { return JSON.parse(localStorage.getItem(SYS_ORDER_KEY) || '[]'); } catch (e) { return []; }
    })());
    const orderedSystems = computed(() => {
      const order = sysOrder.value;
      if (!Array.isArray(order) || !order.length) return systems.value;
      const map = new Map(systems.value.map(s => [s.id, s]));
      const ordered = order.map(id => map.get(id)).filter(Boolean);
      // 新系统（不在保存顺序中）追加到末尾
      for (const s of systems.value) if (!order.includes(s.id)) ordered.push(s);
      return ordered;
    });
    function saveSysOrder() { localStorage.setItem(SYS_ORDER_KEY, JSON.stringify(sysOrder.value)); }
    let dragSysId = null;
    function onSysDragStart(id) { dragSysId = id; }
    function onSysDrop(targetId) {
      if (dragSysId == null || dragSysId === targetId) return;
      let arr = sysOrder.value.slice();
      // 若当前顺序为空或缺失，先以现有系统列表初始化
      if (!arr.length || !arr.includes(dragSysId) || !arr.includes(targetId)) {
        arr = systems.value.map(s => s.id);
      }
      arr.splice(arr.indexOf(dragSysId), 1);
      arr.splice(arr.indexOf(targetId), 0, dragSysId);
      sysOrder.value = arr;
      saveSysOrder();
      dragSysId = null;
    }

    async function loadSystems() {
      const offset = (sysPage.value - 1) * sysPageSize.value;
      const r = await api(`/api/systems?limit=${sysPageSize.value}&offset=${offset}`);
      systems.value = r.items || [];
      sysTotal.value = r.total || 0;
      const want = props.initialSystemId;
      if (want && systems.value.find(s => s.id === want)) {
        selectSystem(want);
      } else if (systems.value.length && !selected.value) {
        selectSystem(systems.value[0].id);
      }
    }
    async function selectSystem(id) {
      selected.value = id;
      userQ.value = '';
      loadingUsers.value = true;
      try {
        const uOffset = (userPage.value - 1) * userPageSize.value;
        const u = await api(`/api/systems/${id}/users?limit=${userPageSize.value}&offset=${uOffset}`);
        users.value = u.items || [];
        usersTotal.value = u.total || 0;
      } finally { loadingUsers.value = false; }
    }
    async function loadUsers() {
      if (!selected.value) return;
      loadingUsers.value = true;
      try {
        const uOffset = (userPage.value - 1) * userPageSize.value;
        const u = await api(`/api/systems/${selected.value}/users?limit=${userPageSize.value}&offset=${uOffset}&q=${encodeURIComponent(userQ.value)}`);
        users.value = u.items || [];
        usersTotal.value = u.total || 0;
      } finally { loadingUsers.value = false; }
    }
    // 切换系统/数据更新后强制 el-table 重新计算列宽，防止残留上一次的横向溢出布局
    const usersTableRef = ref(null);
    watch([users, selected], () => {
      nextTick(() => { usersTableRef.value && usersTableRef.value.doLayout && usersTableRef.value.doLayout(); });
    });
    let userSearchTimer;
    function onUserQChange() {
      clearTimeout(userSearchTimer);
      userSearchTimer = setTimeout(() => { userPage.value = 1; loadUsers(); }, 300);
    }
    function openEdit(s) {
      Object.assign(editForm, {
        id: s.id, name: s.name, base_url: s.base_url || '', username: '',
      });
      editVisible.value = true;
    }
    async function saveEdit() {
      if (!editForm.name.trim()) { ElMessage.error('请填写系统名称'); return; }
      await api(`/api/systems/${editForm.id}`, {
        method: 'PUT',
        body: JSON.stringify({
          name: editForm.name.trim(),
        }),
      });
      ElMessage.success('已保存');
      editVisible.value = false;
      await loadSystems();
      selectSystem(editForm.id);
    }
    onMounted(loadSystems);
    return () => h('div', { style: 'display:flex;gap:16px;' }, [
      h('div', { style: 'width:240px;' }, [
        h('div', { class: 'card' }, [
          h('div', { class: 'card-title' }, [
            h('span', null, '系统列表'),
            h('span', { class: 'sub', title: '按住卡片可拖拽调整顺序' }, '可拖拽排序'),
          ]),
          h('div', null, orderedSystems.value.map(s => h('div', {
            class: `sys-card type-${s.type}`,
            draggable: true,
            style: `margin-bottom:8px;${selected.value === s.id ? 'border-color:#165dff;background:#f7f9ff;' : ''}`,
            onClick: () => { userPage.value = 1; selectSystem(s.id); },
            onDragstart: () => onSysDragStart(s.id),
            onDragover: e => e.preventDefault(),
            onDrop: () => onSysDrop(s.id),
          }, [
            h('div', { class: 'name' }, [
              h('span', null, s.name),
              h('span', { class: 'type-tag' }, SYSTEM_TYPE_LABEL[s.type] || s.type),
            ]),
            h('div', { class: 'row muted', style: 'font-size:12px;' },
              s.base_url || '内置配置（.env）'),
          ]))),
          sysTotal.value > sysPageSize.value ? el('el-pagination', {
            layout: 'prev, pager, next',
            total: sysTotal.value, pageSize: sysPageSize.value, currentPage: sysPage.value,
            small: true, style: 'margin-top:8px;justify-content:center;',
            onCurrentChange: v => { sysPage.value = v; loadSystems(); },
          }) : null,
        ]),
      ]),
      h('div', { style: 'flex:1;' }, [
        // 系统详情卡片
        h('div', { class: 'card' }, [
          h('div', { class: 'card-title' }, [
            h('span', null, curSystem.value ? ('系统详情 · ' + curSystem.value.name) : '系统详情'),
            h('span', { class: 'sub' }, curSystem.value ? (SYSTEM_TYPE_LABEL[curSystem.value.type] || curSystem.value.type) : ''),
          ]),
          curSystem.value ? h('div', null, [
            h('div', { class: 'detail-grid' }, [
              h('div', { class: 'detail-item' }, [
                h('div', { class: 'dl' }, '系统名称'),
                h('div', { class: 'dv' }, curSystem.value.name),
              ]),
              h('div', { class: 'detail-item' }, [
                h('div', { class: 'dl' }, '系统类型'),
                h('div', { class: 'dv' }, SYSTEM_TYPE_LABEL[curSystem.value.type] || curSystem.value.type),
              ]),
              h('div', { class: 'detail-item' }, [
                h('div', { class: 'dl' }, 'API 地址'),
                h('div', { class: 'dv' },
                  curSystem.value.base_url
                    ? curSystem.value.base_url
                    : h('span', { class: 'muted' }, '内置配置（见 .env）')),
              ]),
              h('div', { class: 'detail-item' }, [
                h('div', { class: 'dl' }, '凭据'),
                h('div', { class: 'dv' }, curSystem.value.has_credential ? '已配置' : h('span', { class: 'muted' }, '未配置')),
              ]),
              h('div', { class: 'detail-item' }, [
                h('div', { class: 'dl' }, '启用状态'),
                h('div', { class: 'dv' }, curSystem.value.enabled ? '已启用' : h('span', { class: 'muted' }, '已禁用')),
              ]),
              h('div', { class: 'detail-item' }, [
                h('div', { class: 'dl' }, '最近采集时间'),
                h('div', { class: 'dv' },
                  curSystem.value.last_collect_at
                    ? fmtTime(curSystem.value.last_collect_at)
                        + (curSystem.value.last_collect_success === false ? '（失败）' : '')
                    : h('span', { class: 'muted' }, '尚未采集')),
              ]),
            ]),
            h('div', { style: 'margin-top:12px;' }, [
              el('el-button', { type: 'primary', size: 'small', onClick: () => openEdit(curSystem.value) }, '编辑 / 重命名'),
            ]),
          ]) : h('div', { class: 'empty' }, '请在左侧选择系统'),
        ]),
        h('div', { class: 'card' }, [
          h('div', { class: 'card-title' }, [
            h('span', null, '在线用户'),
            h('span', { class: 'sub' }, '共 ' + usersTotal.value + ' 条 · 最新采集快照'),
            h('div', { style: 'flex:1;' }),
            el('el-input', {
              placeholder: '搜索当前设备在线用户（用户名/中文名/IP/MAC/设备）',
              modelValue: userQ.value, clearable: true, size: 'small',
              style: 'width:320px;',
              'onUpdate:modelValue': v => { userQ.value = v; onUserQChange(); },
              onClear: () => { userQ.value = ''; userPage.value = 1; loadUsers(); },
            }),
          ]),
          users.value.length ? el('el-table', {
            ref: usersTableRef,
            data: users.value, size: 'small', border: true,
            'default-sort': { prop: 'login_at', order: 'descending' },
          }, [
            el('el-table-column', { prop: 'user_name', label: '用户名', width: 100, showOverflowTooltip: true }),
            // aTrust：除组织架构外各列固定宽度，仅组织架构弹性自适应剩余空间
            curSystem.value && curSystem.value.type === 'atrust'
              ? [
                  el('el-table-column', { prop: 'display_name', label: '中文名', width: 90 },
                    { default: ({ row }) => row.display_name || '-' }),
                  el('el-table-column', { prop: 'remote_ip', label: '登录IP', width: 120 },
                    { default: ({ row }) => row.remote_ip || row.ip || '-' }),
                  el('el-table-column', { prop: 'virtual_ip', label: '虚拟IP', width: 120 },
                    { default: ({ row }) => row.virtual_ip || '-' }),
                  el('el-table-column', { prop: 'group_path', label: '所属组织架构', showOverflowTooltip: true },
                    { default: ({ row }) => row.group_path || '-' }),
                  el('el-table-column', { prop: 'os', label: '操作系统', width: 90 },
                    { default: ({ row }) => row.os || '-' }),
                  el('el-table-column', { prop: 'browser', label: '客户端', width: 100, showOverflowTooltip: true },
                    { default: ({ row }) => row.browser || '-' }),
                  el('el-table-column', { label: '在线时间', width: 150, sortable: true, prop: 'login_at' },
                    { default: ({ row }) => fmtTime(row.login_at) }),
                ]
              : [
                  el('el-table-column', { prop: 'ip', label: 'IP', width: 120 }),
                  el('el-table-column', { prop: 'mac', label: 'MAC', width: 160 }),
                  el('el-table-column', { prop: 'device', label: '设备', minWidth: 100, showOverflowTooltip: true }),
                  // Aruba 无线：展示所在 AP（无登录时间），不展示登录时间列
                  curSystem.value && curSystem.value.type === 'aruba_mm'
                    ? [
                        el('el-table-column', { prop: 'ap_name', label: 'AP', minWidth: 140, showOverflowTooltip: true },
                          { default: ({ row }) => row.ap_name || '-' }),
                      ]
                    : [
                        el('el-table-column', { label: '登录时间', width: 150, sortable: true, prop: 'login_at' },
                          { default: ({ row }) => fmtTime(row.login_at) }),
                      ],
                ],
          ]) : h('div', { class: 'empty' }, '暂无在线用户'),
          el('el-pagination', {
            layout: 'total, prev, pager, next, sizes',
            total: usersTotal.value, pageSize: userPageSize.value, currentPage: userPage.value,
            pageSizes: [50, 100, 200],
            style: 'margin-top:12px;justify-content:flex-end;',
            onCurrentChange: v => { userPage.value = v; loadUsers(); },
            onSizeChange: v => { userPageSize.value = v; userPage.value = 1; loadUsers(); },
          }),
        ]),
      ]),
      // 编辑弹窗（仅重命名）
      el('el-dialog', {
        modelValue: editVisible.value,
        'onUpdate:modelValue': v => editVisible.value = v,
        title: '编辑系统', width: '480px',
      }, () => h('div', null, [
        h('div', { class: 'form-row' }, [
          h('div', { class: 'field' }, [
            h('label', null, '系统名称 *（用于区分多台设备）'),
            h('input', { value: editForm.name, onInput: e => editForm.name = e.target.value }),
          ]),
        ]),
        h('p', { style: 'color:#86909c;font-size:12px;margin:4px 0 0;' },
          'IP 地址与账号密码请在「系统配置」页维护。'),
        h('div', { style: 'text-align:right;margin-top:16px;' }, [
          el('el-button', { onClick: () => editVisible.value = false }, '取消'),
          el('el-button', { type: 'primary', onClick: saveEdit }, '保存'),
        ]),
      ])),
    ]);
  },
};

/* ---------------- 用户视图 ---------------- */
const UsersView = {
  setup() {
    const q = ref('');
    const users = ref([]);
    const total = ref(0);
    const page = ref(1);
    const pageSize = ref(10);
    const loading = ref(false);
    const detail = ref(null);
    const detailVisible = ref(false);
    const sessCache = ref({}); // uid -> 会话明细列表（懒加载缓存）
    const expandRowKeys = ref([]); // 当前展开的行（默认只展开第一人）
    // 批量精准检索：多个 IP / 用户名（逗号/空格/换行分隔），命中后仅展示基础列，不展开明细
    const exactQ = ref('');
    const exactUsers = ref([]);       // 命中结果（附 query 字段标记由哪个值命中）
    const exactMiss = ref([]);        // 未命中/查询失败的值列表
    const exactTotal = ref(0);
    const exactLoading = ref(false);
    // 逐个值独立检索：某个 IP 不在线/查询失败，标记后继续查其余 IP，互不中断
    async function searchExact() {
      const v = exactQ.value.trim();
      if (!v) { exactUsers.value = []; exactMiss.value = []; exactTotal.value = 0; return; }
      // 拆分多个值：逗号/空格/换行
      const terms = v.split(/[,，\s]+/).filter(t => t);
      exactLoading.value = true;
      try {
        const results = await Promise.allSettled(
          terms.map(t => api(`/api/users?exact=${encodeURIComponent(t)}&limit=200&offset=0`)
            .then(r => ({ query: t, items: r.items || [] })))
        );
        const hit = [];
        const miss = [];
        results.forEach((res, i) => {
          const t = terms[i];
          if (res.status === 'fulfilled' && res.value.items.length) {
            res.value.items.forEach(it => hit.push({ ...it, _query: t }));
          } else {
            // 查询失败 或 命中为空 → 记为该值不在线/失败
            miss.push(t);
          }
        });
        exactUsers.value = hit;
        exactMiss.value = miss;
        exactTotal.value = hit.length;
      } finally { exactLoading.value = false; }
    }

    async function load() {
      // 空关键词不查询，保持空态（清空输入框时也清空结果）
      if (!q.value.trim()) {
        users.value = [];
        total.value = 0;
        expandRowKeys.value = [];
        return;
      }
      loading.value = true;
      try {
        const offset = (page.value - 1) * pageSize.value;
        const r = await api(`/api/users?q=${encodeURIComponent(q.value)}&limit=${pageSize.value}&offset=${offset}`);
        users.value = r.items || [];
        total.value = r.total || 0;
      } finally { loading.value = false; }
    }
    async function openDetail(uid) {
      detail.value = await api('/api/users/' + uid);
      detailVisible.value = true;
    }
    async function loadSessions(uid) {
      if (sessCache.value[uid]) return;
      try {
        const d = await api('/api/users/' + uid);
        sessCache.value = { ...sessCache.value, [uid]: d.sessions || [] };
      } catch (e) {
        sessCache.value = { ...sessCache.value, [uid]: [] };
      }
    }
    function onExpand(row, expandedRows) {
      // 同步受控展开状态，展开时懒加载该用户明细
      expandRowKeys.value = expandedRows.map(r => r.id);
      if (expandedRows.some(r => r.id === row.id)) loadSessions(row.id);
    }
    async function saveDepartment() {
      await api(`/api/users/${detail.value.user.id}/department`, {
        method: 'PUT',
        body: JSON.stringify({ department: detail.value.user.department || '' }),
      });
      ElMessage.success('部门已保存');
      load();
    }
    // 空态不预加载：仅输入关键词后才查询，避免无意义地展示全部用户
    let timer;
    watch(q, () => {
      clearTimeout(timer);
      timer = setTimeout(() => { page.value = 1; load(); }, 300);
    });
    return () => h('div', null, [
      h('div', { class: 'card' }, [
        h('div', { class: 'user-search-bar' }, [
          el('el-input', {
            placeholder: '搜索用户名 / 中文名 / IP / MAC（留空显示全部）',
            modelValue: q.value, clearable: true, style: 'width:420px;',
            'onUpdate:modelValue': v => q.value = v,
            onKeyup: e => e.key === 'Enter' && load(),
          }),
          el('el-button', { type: 'primary', size: 'small', onClick: load }, '搜索'),
        ]),
        users.value.length ? el('el-table', {
          data: users.value, size: 'small', border: true, rowKey: 'id',
        }, [
          el('el-table-column', { prop: 'system_name', label: '系统', width: 120 }),
          el('el-table-column', { label: '用户名', width: 140 }, {
            default: ({ row }) => row.unified_id
              ? h('a', { style: 'color:#165dff;cursor:pointer;', onClick: () => openDetail(row.unified_id) }, row.user_name || '-')
              : (row.user_name || '-'),
          }),
          el('el-table-column', { label: '中文名', width: 110 }, {
            default: ({ row }) => row.display_name || '-',
          }),
          el('el-table-column', { prop: 'ip', label: 'IP', width: 130 }),
          el('el-table-column', { prop: 'mac', label: 'MAC', width: 170 }),
          el('el-table-column', { prop: 'device', label: '设备', minWidth: 120, showOverflowTooltip: true }),
          el('el-table-column', { label: '登录时间', width: 160 }, {
            default: ({ row }) => fmtTime(row.login_at),
          }),
        ]) : h('div', { class: 'empty' }, q.value.trim() ? '未找到匹配用户' : '输入用户名 / 中文名 / IP / MAC 搜索用户'),
        el('el-pagination', {
          layout: 'total, prev, pager, next, sizes',
          total: total.value, pageSize: pageSize.value, currentPage: page.value,
          pageSizes: [10, 20, 50, 100],
          style: 'margin-top:12px;justify-content:flex-end;',
          onCurrentChange: v => { page.value = v; load(); },
          onSizeChange: v => { pageSize.value = v; page.value = 1; load(); },
        }),
      ]),
      // 批量精准检索区块：多个 IP / 用户名精准匹配，只展示基础列，不展开明细
      h('div', { class: 'card' }, [
        h('div', { class: 'card-title' }, [
          h('span', null, '批量精准检索'),
          h('span', { class: 'sub' }, '输入多个 IP 或用户名（逗号 / 空格 / 换行分隔），精准匹配'),
        ]),
        h('div', { class: 'user-search-bar exact' }, [
          el('el-input', {
            type: 'textarea',
            placeholder: '例如：\n192.0.2.10\n192.0.2.20\nuser.a\nuser.b',
            modelValue: exactQ.value, clearable: true,
            style: 'width:560px;',
            rows: 4, resize: 'vertical',
            'onUpdate:modelValue': v => exactQ.value = v,
          }),
          el('el-button', { type: 'primary', size: 'small', style: 'align-self:flex-start;', loading: exactLoading.value, onClick: searchExact }, '精准检索'),
        ]),
        exactQ.value.trim() ? [
          exactUsers.value.length ? el('el-table', {
            data: exactUsers.value, size: 'small', border: true, rowKey: 'id',
          }, [
            el('el-table-column', { prop: '_query', label: '查询值', width: 150, showOverflowTooltip: true },
              { default: ({ row }) => row._query || '-' }),
            el('el-table-column', { prop: 'user_name', label: '用户名', minWidth: 140, showOverflowTooltip: true },
              { default: ({ row }) => row.user_name || '-' }),
            el('el-table-column', { prop: 'display_name', label: '中文名', minWidth: 100 },
              { default: ({ row }) => row.display_name || '-' }),
            el('el-table-column', { prop: 'ip', label: 'IP', minWidth: 130 }),
            el('el-table-column', { prop: 'mac', label: 'MAC', minWidth: 150 }),
            el('el-table-column', { label: '最后在线', minWidth: 140 },
              { default: ({ row }) => fmtTime(row.last_seen_at) }),
          ]) : null,
          exactMiss.value.length ? h('div', { class: 'exact-miss' }, [
            h('div', { class: 'exact-miss-title' }, `以下 ${exactMiss.value.length} 个值未在线 / 查询失败：`),
            h('div', { class: 'exact-miss-list' },
              exactMiss.value.map(t => h('span', { class: 'exact-miss-tag' }, t))),
          ]) : null,
          !exactUsers.value.length && !exactMiss.value.length
            ? h('div', { class: 'empty' }, '未找到匹配结果') : null,
        ] : null,
        exactTotal.value > 200 ? h('div', { style: 'color:#86909c;font-size:12px;margin-top:8px;' },
          `共 ${exactTotal.value} 条，仅展示前 200 条，请收窄检索条件`) : null,
      ]),
      el('el-drawer', {
        modelValue: detailVisible.value,
        'onUpdate:modelValue': v => detailVisible.value = v,
        title: '用户详情', size: '50%',
      }, detail.value ? () => h('div', { class: 'user-detail' }, [
        h('div', { class: 'stat-row' }, [
          h('div', { class: 'item' }, [
            h('div', { class: 'label' }, '用户名'),
            h('div', { class: 'value' }, detail.value.user.user_name || '-'),
          ]),
          h('div', { class: 'item' }, [
            h('div', { class: 'label' }, 'IP'),
            h('div', { class: 'value' }, detail.value.user.ip || '-'),
          ]),
          h('div', { class: 'item' }, [
            h('div', { class: 'label' }, 'MAC'),
            h('div', { class: 'value' }, detail.value.user.mac || '-'),
          ]),
        ]),
        h('div', { class: 'form-row' }, [
          h('div', { class: 'field' }, [
            h('label', null, '部门（可手动维护）'),
            h('input', {
              value: detail.value.user.department || '',
              onInput: e => detail.value.user.department = e.target.value,
            }),
          ]),
        ]),
        el('el-button', { type: 'primary', size: 'small', onClick: saveDepartment }, '保存部门'),
        h('h4', { style: 'margin:24px 0 12px;' }, '各系统在线会话'),
        detail.value.sessions.length ? el('el-table', {
          data: detail.value.sessions, size: 'small', border: true,
        }, [
          el('el-table-column', { prop: 'system_name', label: '系统', width: 130 }),
          el('el-table-column', { prop: 'ip', label: 'IP', width: 130 }),
          el('el-table-column', { prop: 'mac', label: 'MAC', width: 170 }),
          el('el-table-column', { prop: 'device', label: '设备' }),
          el('el-table-column', { label: '登录时间', width: 160 },
            { default: ({ row }) => fmtTime(row.login_at) }),
          el('el-table-column', { label: '在线时长', width: 100 },
            { default: ({ row }) => fmtDuration(row.duration_seconds) }),
          el('el-table-column', { label: '下行', width: 90 },
            { default: ({ row }) => fmtBytes(row.traffic_in_bytes) }),
          el('el-table-column', { label: '上行', width: 90 },
            { default: ({ row }) => fmtBytes(row.traffic_out_bytes) }),
        ]) : h('div', { class: 'empty' }, '该用户当前无在线会话'),
      ]) : () => h('div', null, '加载中...'),
      ),
    ]);
  },
};

/* ---------------- 网络视图（4 个查询维度，分页） ---------------- */
const NETWORK_TYPE_LABEL = { wired: '有线', wireless: '无线', vpn: 'VPN', guest: '访客', unknown: '未知' };

const NetworkView = {
  setup() {
    const tab = ref('ac');
    const stats = ref(null);
    const rows = ref([]);
    const total = ref(0);
    const page = ref(1);
    const pageSize = ref(50);
    const userQuery = ref('');
    const userResult = ref(null);
    const loading = ref(false);

    async function loadStats() {
      try { stats.value = await api('/api/network/stats'); } catch (e) {}
    }
    async function loadTab(t) {
      loading.value = true;
      try {
        const offset = (page.value - 1) * pageSize.value;
        let r;
        if (t === 'ac') r = await api(`/api/network/ac?limit=${pageSize.value}&offset=${offset}`);
        else if (t === 'wireless') r = await api(`/api/network/wireless?limit=${pageSize.value}&offset=${offset}`);
        else if (t === 'vpn') r = await api(`/api/network/vpn?limit=${pageSize.value}&offset=${offset}`);
        else { loading.value = false; return; }
        rows.value = r.items || [];
        total.value = r.total || 0;
      } catch (e) {
        ElMessage.error(e.message);
      } finally { loading.value = false; }
    }
    function switchTab(t) {
      tab.value = t;
      page.value = 1;
      if (t === 'user') { userResult.value = null; return; }
      loadTab(t);
    }
    async function searchUser() {
      if (!userQuery.value.trim()) { ElMessage.warning('请输入用户名/IP/MAC'); return; }
      loading.value = true;
      try {
        userResult.value = await api('/api/network/user/' + encodeURIComponent(userQuery.value.trim()));
      } catch (e) {
        ElMessage.error(e.message);
        userResult.value = null;
      } finally { loading.value = false; }
    }

    onMounted(() => { loadStats(); loadTab('ac'); });

    function renderTable(list) {
      if (!list.length) return h('div', { class: 'empty' }, '暂无数据');
      return el('el-table', { data: list, size: 'small', border: true }, [
        el('el-table-column', { prop: 'user_name', label: '用户名', width: 150, showOverflowTooltip: true }),
        el('el-table-column', { prop: 'ip', label: 'IP', width: 140 }),
        el('el-table-column', { prop: 'mac', label: 'MAC', width: 170 }),
        el('el-table-column', { prop: 'device', label: '设备', width: 120 }),
        el('el-table-column', { prop: 'ap_name', label: 'AP', width: 130, showOverflowTooltip: true },
          { default: ({ row }) => row.ap_name || '-' }),
        el('el-table-column', { label: '网络类型', width: 90 }, {
          default: ({ row }) => NETWORK_TYPE_LABEL[row.network_type] || row.network_type || '-',
        }),
        el('el-table-column', { prop: 'system_name', label: '来源系统', width: 130 }),
        el('el-table-column', { label: '登录时间', width: 160 }, {
          default: ({ row }) => fmtTime(row.login_at),
        }),
      ]);
    }

    function renderPager() {
      if (!total.value) return null;
      return el('el-pagination', {
        layout: 'total, prev, pager, next, sizes',
        total: total.value, pageSize: pageSize.value, currentPage: page.value,
        pageSizes: [50, 100, 200, 500],
        style: 'margin-top:12px;justify-content:flex-end;',
        onCurrentChange: v => { page.value = v; loadTab(tab.value); },
        onSizeChange: v => { pageSize.value = v; page.value = 1; loadTab(tab.value); },
      });
    }

    return () => h('div', null, [
      // 顶部统计卡片
      h('div', { class: 'stat-grid' }, [
        h('div', { class: 'stat-card' }, [
          h('div', { class: 'label' }, '深信服（有线+无线+访客）'),
          h('div', { class: 'value' }, stats.value?.ac ?? '-'),
        ]),
        h('div', { class: 'stat-card' }, [
          h('div', { class: 'label' }, '无线（全部设备）'),
          h('div', { class: 'value' }, stats.value?.wireless ?? '-'),
        ]),
        h('div', { class: 'stat-card' }, [
          h('div', { class: 'label' }, 'VPN（aTrust）'),
          h('div', { class: 'value' }, stats.value?.vpn ?? '-'),
        ]),
        h('div', { class: 'stat-card' }, [
          h('div', { class: 'label' }, '会话总数'),
          h('div', { class: 'value' }, stats.value?.total ?? '-'),
        ]),
      ]),

      // Tab 切换
      h('div', { class: 'card' }, [
        el('el-tabs', { modelValue: tab.value, 'onUpdate:modelValue': v => switchTab(v) }, [
          el('el-tab-pane', { label: '深信服全部', name: 'ac' }, [
            rows.value.length ? renderTable(rows.value) : h('div', { class: 'empty', style: 'padding:24px 0;line-height:1.8;' }, [
              h('div', null, '深信服 AC 暂无数据'),
              h('div', { style: 'font-size:12px;color:#86909c;' },
                '请确认 AC 的账号密码已在服务端 .env 配置并启用采集（约 5 分钟后出数据）'),
            ]),
            renderPager(),
          ]),
          el('el-tab-pane', { label: '无线数据', name: 'wireless' }, [
            renderTable(rows.value),
            renderPager(),
          ]),
          el('el-tab-pane', { label: 'VPN数据', name: 'vpn' }, [
            renderTable(rows.value),
            renderPager(),
          ]),
          el('el-tab-pane', { label: '单用户查询', name: 'user' }, [
            h('div', { style: 'margin-top:12px;' }, [
              h('div', { class: 'toolbar' }, [
                h('span', { style: 'font-weight:600;' }, '单用户网络数据查询'),
                h('div', { class: 'spacer' }),
                el('el-input', {
                  placeholder: '输入用户名 / 中文名 / IP / MAC',
                  modelValue: userQuery.value, clearable: true, style: 'width:260px;',
                  'onUpdate:modelValue': v => userQuery.value = v,
                  onKeyup: e => e.key === 'Enter' && searchUser(),
                }),
                el('el-button', { type: 'primary', size: 'small', onClick: searchUser }, '查询'),
              ]),
              userResult.value ? h('div', { style: 'margin-top:12px;' }, [
                h('div', { class: 'stat-row', style: 'margin-bottom:12px;' }, [
                  h('div', { class: 'item' }, [
                    h('div', { class: 'label' }, '查询对象'),
                    h('div', { class: 'value' }, userResult.value.query),
                  ]),
                  h('div', { class: 'item' }, [
                    h('div', { class: 'label' }, '匹配会话数'),
                    h('div', { class: 'value' }, userResult.value.total),
                  ]),
                ]),
                Object.entries(userResult.value.sessions || {}).map(([type, list]) => h('div', { style: 'margin-bottom:16px;' }, [
                  h('h4', { style: 'margin:8px 0;' },
                    (NETWORK_TYPE_LABEL[type] || type) + '（' + list.length + ' 条）'),
                  el('el-table', { data: list, size: 'small', border: true }, [
                    el('el-table-column', { prop: 'user_name', label: '用户名', width: 150, showOverflowTooltip: true }),
                    el('el-table-column', { prop: 'ip', label: 'IP', width: 140 }),
                    el('el-table-column', { prop: 'mac', label: 'MAC', width: 170 }),
                    el('el-table-column', { prop: 'device', label: '设备', width: 120 }),
                    el('el-table-column', { prop: 'ap_name', label: 'AP', width: 130, showOverflowTooltip: true },
                      { default: ({ row }) => row.ap_name || '-' }),
                    el('el-table-column', { prop: 'system_name', label: '来源系统', width: 130 }),
                    el('el-table-column', { label: '登录时间', width: 160 }, {
                      default: ({ row }) => fmtTime(row.login_at),
                    }),
                  ]),
                ])),
                !Object.keys(userResult.value.sessions || {}).length ? h('div', { class: 'empty' }, '该用户当前无在线会话') : null,
              ]) : h('div', { class: 'empty', style: 'margin-top:12px;' }, '输入用户名/中文名/IP/MAC 查询该用户在所有网络系统的数据'),
            ]),
          ]),
        ]),
      ]),
    ]);
  },
};

/* ---------------- 操作日志视图 ---------------- */
const OP_ACTION_LABEL = {
  login: '登录', logout: '退出', query: '查询',
  create: '新建', update: '修改', delete: '删除', collect: '采集',
};

const OpLogsView = {
  setup() {
    const q = ref('');
    const action = ref('');
    const items = ref([]);
    const total = ref(0);
    const page = ref(1);
    const pageSize = ref(50);
    const loading = ref(false);

    async function load() {
      loading.value = true;
      try {
        const offset = (page.value - 1) * pageSize.value;
        const r = await api(`/api/oplogs?q=${encodeURIComponent(q.value)}&action=${encodeURIComponent(action.value)}&limit=${pageSize.value}&offset=${offset}`);
        items.value = r.items || [];
        total.value = r.total || 0;
      } finally { loading.value = false; }
    }
    function resetAndLoad() { page.value = 1; load(); }
    onMounted(load);
    let timer;
    watch(q, () => { clearTimeout(timer); timer = setTimeout(resetAndLoad, 300); });
    watch(action, resetAndLoad);
    return () => h('div', null, [
      h('div', { class: 'card' }, [
        h('div', { class: 'toolbar' }, [
          h('span', { style: 'font-weight:600;' }, '操作日志'),
          h('div', { class: 'spacer' }),
          el('el-select', {
            modelValue: action.value, clearable: true, placeholder: '全部动作',
            style: 'width:130px;', 'onUpdate:modelValue': v => action.value = v || '',
          }, Object.entries(OP_ACTION_LABEL).map(([k, v]) =>
            h(resolveComponent('el-option'), { key: k, value: k, label: v }))),
          el('el-input', {
            placeholder: '按操作人/对象搜索', clearable: true, style: 'width:220px;',
            modelValue: q.value, 'onUpdate:modelValue': v => q.value = v,
          }),
          el('el-button', { type: 'primary', size: 'small', onClick: load }, '刷新'),
        ]),
        items.value.length ? el('el-table', {
          data: items.value, size: 'small', border: true,
        }, [
          el('el-table-column', { label: '时间', width: 170 },
            { default: ({ row }) => fmtTime(row.created_at) }),
          el('el-table-column', { prop: 'username', label: '操作人', width: 110 }),
          el('el-table-column', { label: '动作', width: 90 }, {
            default: ({ row }) => {
              const t = OP_ACTION_LABEL[row.action] || row.action;
              const color = { login: '#00b42a', delete: '#f53f3f', create: '#165dff', update: '#ff7d00', collect: '#722ed1' }[row.action] || '#4e5969';
              return h('span', { style: `color:${color};font-weight:600;` }, t);
            },
          }),
          el('el-table-column', { prop: 'target', label: '对象', width: 180, showOverflowTooltip: true },
            { default: ({ row }) => row.target || '-' }),
          el('el-table-column', { prop: 'detail', label: '详情', showOverflowTooltip: true },
            { default: ({ row }) => row.detail || '-' }),
          el('el-table-column', { prop: 'client_ip', label: '来源 IP', width: 140 },
            { default: ({ row }) => row.client_ip || '-' }),
        ]) : h('div', { class: 'empty' }, '暂无日志'),
        el('el-pagination', {
          layout: 'total, prev, pager, next, sizes',
          total: total.value, pageSize: pageSize.value, currentPage: page.value,
          pageSizes: [50, 100, 200],
          style: 'margin-top:12px;justify-content:flex-end;',
          onCurrentChange: v => { page.value = v; load(); },
          onSizeChange: v => { pageSize.value = v; page.value = 1; load(); },
        }),
      ]),
    ]);
  },
};

/* ---------------- 配置视图 ---------------- */
const ConfigView = {
  setup() {
    const systems = ref([]);
    const dialogVisible = ref(false);
    const editing = ref(null);
    const form = reactive({
      id: null, name: '', type: 'ac', base_url: '', username: '', credential: '', enabled: true,
    });

    async function load() {
      const r = await api('/api/systems?limit=100&offset=0');
      systems.value = r.items || [];
    }
    function openCreate() {
      editing.value = null;
      Object.assign(form, { id: null, name: '', type: 'ac', base_url: '', username: '', credential: '', enabled: true });
      dialogVisible.value = true;
    }
    function openEdit(s) {
      editing.value = s;
      Object.assign(form, {
        id: s.id, name: s.name, type: s.type,
        base_url: s.base_url || '', username: '',
        credential: '', enabled: s.enabled,
      });
      dialogVisible.value = true;
    }
    async function save() {
      if (!form.name) { ElMessage.error('请填写系统名称'); return; }
      const body = {
        name: form.name, type: form.type, base_url: form.base_url.trim(),
        enabled: form.enabled,
      };
      if (editing.value) {
        await api(`/api/systems/${form.id}`, { method: 'PUT', body: JSON.stringify(body) });
        ElMessage.success('已保存');
      } else {
        await api('/api/systems', { method: 'POST', body: JSON.stringify(body) });
        ElMessage.success('已创建');
      }
      dialogVisible.value = false;
      load();
    }
    async function remove(s) {
      try {
        await ElMessageBox.confirm(`确认删除系统 ${s.name}？相关采集数据将一并删除。`, '提示', {
          type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消',
        });
        await api(`/api/systems/${s.id}`, { method: 'DELETE' });
        ElMessage.success('已删除');
        load();
      } catch (e) { /* 取消 */ }
    }
    async function collectNow() {
      try {
        ElMessage.info('正在触发采集...');
        const r = await api('/api/collect/now', { method: 'POST' });
        if (r && r.ok === false) {
          ElMessage.warning(r.message || '已有采集任务正在运行');
          return;
        }
        ElMessage.success('采集完成');
        load();
      } catch (e) { ElMessage.error(e.message); }
    }
    onMounted(load);
    return () => h('div', null, [
      h('div', { class: 'card' }, [
        h('div', { class: 'toolbar' }, [
          h('span', { style: 'font-weight:600;' }, '系统接入配置'),
          h('div', { class: 'spacer' }),
          el('el-button', { type: 'success', size: 'small', onClick: collectNow }, '立即采集一次'),
          el('el-button', { type: 'primary', size: 'small', onClick: openCreate }, '新建系统'),
        ]),
        h('p', { style: 'color:#86909c;font-size:12px;margin-bottom:12px;line-height:1.6;' },
          '说明：各系统的 API 地址、账号与密码默认统一配置在后端 .env（服务端），此处不回显明文、无需填写。' +
          '如需按台覆盖地址，可点「编辑」填写 base_url（账号密码仍走 .env）。多台 AC 可点「新建系统」添加，用名称区分。'),
        el('el-table', { data: systems.value, size: 'small', border: true }, [
          el('el-table-column', { prop: 'name', label: '系统名称', width: 160 }),
          el('el-table-column', { label: '类型', width: 130 }, {
            default: ({ row }) => SYSTEM_TYPE_LABEL[row.type] || row.type,
          }),
          el('el-table-column', { prop: 'base_url', label: 'IP 地址', showOverflowTooltip: true },
            { default: ({ row }) => row.base_url || '内置配置（.env）' }),
          el('el-table-column', { label: '凭据', width: 80 }, {
            default: ({ row }) => row.has_credential ? '已配置' : h('span', { class: 'muted', style: 'color:#86909c;' }, '未配置'),
          }),
          el('el-table-column', { label: '启用', width: 70 }, {
            default: ({ row }) => row.enabled ? '是' : '否',
          }),
          el('el-table-column', { label: '操作', width: 130 }, {
            default: ({ row }) => h('div', null, [
              el('el-button', { link: true, type: 'primary', size: 'small', onClick: () => openEdit(row) }, '编辑'),
              el('el-button', { link: true, type: 'danger', size: 'small', onClick: () => remove(row) }, '删除'),
            ]),
          }),
        ]),
      ]),
      el('el-dialog', {
        modelValue: dialogVisible.value,
        'onUpdate:modelValue': v => dialogVisible.value = v,
        title: editing.value ? '编辑系统' : '新建系统', width: '520px',
      }, () => h('div', null, [
        h('div', { class: 'form-row' }, [
          h('div', { class: 'field' }, [
            h('label', null, '系统名称 *'),
            h('input', { value: form.name, onInput: e => form.name = e.target.value }),
          ]),
          h('div', { class: 'field' }, [
            h('label', null, '系统类型'),
            h('select', {
              value: form.type, disabled: !!editing.value,
              onChange: e => form.type = e.target.value,
            }, [
              h('option', { value: 'ac' }, '深信服 AC'),
              h('option', { value: 'aruba_mm' }, 'Aruba MM'),
              h('option', { value: 'atrust' }, '深信服 aTrust'),
            ]),
          ]),
        ]),
        h('div', { class: 'form-row' }, [
          h('div', { class: 'field' }, [
            h('label', null, 'IP 地址（含协议与端口，如 https://ac.example.com:11443）'),
            h('input', { value: form.base_url, placeholder: 'https://ac.example.com:11443',
                         onInput: e => form.base_url = e.target.value }),
          ]),
        ]),
        h('div', { class: 'form-row' }, [
          h('div', { class: 'field' }, [
            h('label', null, '启用采集'),
            h('select', { value: form.enabled, onChange: e => form.enabled = e.target.value === 'true' },
              [h('option', { value: 'true' }, '启用'), h('option', { value: 'false' }, '禁用')]),
          ]),
        ]),
        h('p', { style: 'color:#86909c;font-size:12px;margin-top:8px;' },
          '账号与密码统一在服务端 .env 配置，此处不回显、不可改；如需修改请直接编辑服务器 .env 后重启服务。'),
        h('div', { style: 'text-align:right;margin-top:16px;' }, [
          el('el-button', { onClick: () => dialogVisible.value = false }, '取消'),
          el('el-button', { type: 'primary', onClick: save }, '保存'),
        ]),
      ])),
    ]);
  },
};

/* ---------------- 顶层 App ---------------- */
const App = {
  setup() {
    const logged = ref(!!getToken());
    const nav = ref('overview');
    const targetSystemId = ref(null);

    // 下次采集倒计时：从后端拉真实调度状态（间隔随上班/下班动态变化）
    const collectRemain = ref(0);
    const collectInterval = ref(300);
    const collectIsWorkHours = ref(true);
    let cdTimer = null;

    async function refreshCollectStatus() {
      try {
        const st = await api('/api/collect/status');
        if (st && typeof st.remain_seconds === 'number') {
          collectRemain.value = st.remain_seconds;
          collectInterval.value = st.interval_seconds || 300;
          collectIsWorkHours.value = !!st.is_work_hours;
        }
      } catch (e) { /* 忽略，保持本地倒数 */ }
    }

    function startCountdown() {
      if (cdTimer) clearInterval(cdTimer);
      refreshCollectStatus();
      cdTimer = setInterval(() => {
        collectRemain.value -= 1;
        if (collectRemain.value <= 0) {
          // 到点后重新向后端拉一次，拿到新一轮真实间隔
          refreshCollectStatus();
        }
      }, 1000);
    }

    function gotoSystem(id) {
      targetSystemId.value = id;
      nav.value = 'systems';
    }
    function logout() {
      clearToken();
      logged.value = false;
    }
    onMounted(async () => {
      if (logged.value) {
        let ok = false;
        try { await api('/api/auth/me'); ok = true; }
        catch (e) { logged.value = false; }
        if (ok) startCountdown();
      }
    });
    onUnmounted(() => { if (cdTimer) clearInterval(cdTimer); });
    function fmtCountdown(sec) {
      const m = Math.floor(sec / 60), s = sec % 60;
      return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
    }
    return () => {
      if (!logged.value) {
        return h(LoginView, { onLoggedIn: () => { logged.value = true; startCountdown(); } });
      }
      const navItems = [
        { key: 'overview', label: '总览' },
        { key: 'systems', label: '系统视图' },
        { key: 'users', label: '搜索用户' },
        { key: 'config', label: '系统配置' },
        { key: 'oplogs', label: '操作日志' },
      ];
      let view;
      if (nav.value === 'overview') view = h(OverviewView, { onGotoSystem: gotoSystem });
      else if (nav.value === 'systems') view = h(SystemsView, { initialSystemId: targetSystemId.value, key: 'sys-' + targetSystemId.value });
      else if (nav.value === 'users') view = h(UsersView);
      else if (nav.value === 'oplogs') view = h(OpLogsView);
      else if (nav.value === 'config') view = h(ConfigView);
      return h('div', null, [
        h('div', { class: 'app-header' }, [
          h('div', { class: 'logo' }, [
            h('span', { class: 'dot' }),
            h('span', null, '网络用户统一视图'),
          ]),
          h('div', { class: 'spacer' }),
          h('div', { class: 'user-area' }, [
            h('span', null, 'admin'),
            h('button', { class: 'btn-text', onClick: logout }, '退出'),
          ]),
        ]),
        h('div', { class: 'app-body' }, [
          h('div', { class: 'app-side' }, navItems.map(it => h('div', {
            class: `nav-item${nav.value === it.key ? ' active' : ''}`,
            onClick: () => nav.value = it.key,
          }, it.label))),
          h('div', { class: 'app-main' }, [view]),
        ]),
        h('div', { class: 'countdown-bar' }, [
          h('span', { class: 'cd-label' }, '下次数据采集倒计时'),
          h('span', { class: 'cd-time' }, fmtCountdown(collectRemain.value)),
          h('span', { class: 'cd-hint' }, (collectIsWorkHours.value ? '上班时段' : '下班时段') + `，每 ${collectInterval.value / 60} 分钟采集一次`),
        ]),
      ]);
    };
  },
};

const app = createApp(App);
app.use(ElementPlus);
app.mount('#app');
