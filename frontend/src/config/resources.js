/**
 * 业务模块的"描述文件"。
 *
 * 原项目一个业务页面 400~600 行（搜索表单 + 表格列 + 分页 + 弹窗 + 增删改查全手写），
 * 17 个模块就是一万多行几乎重复的代码。
 * 这里把每个模块压缩成一份 schema：列、搜索项、表单项、批量动作。
 * 页面本身由 ProTable 组件统一渲染。
 */

/** 账号创建：这条记录是否已经在域控里建好了（状态是「失败：xxx」/「创建中」都算没建好） */
const adUserCreated = (row) => String(row?.status || '') === '已创建'

/** 删除确认框走 HTML 渲染，设备名/备注里的特殊字符先转义，避免被当成标签 */
const escapeHtml = (value) => String(value ?? '').replace(
  /[&<>"']/g,
  (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch])
)

const deviceColumns = [
  { prop: 'device_area', label: '区域' },
  { prop: 'device_type', label: '设备类型' },
  { prop: 'device_vendor', label: '厂商' },
  { prop: 'device_model', label: '型号' },
  { prop: 'device_sn', label: '序列号' },
  { prop: 'device_ip', label: 'IP地址' },
  { prop: 'device_status', label: '状态' },
  { prop: 'is_online', label: '在线', type: 'tag' },
  { prop: 'device_delay', label: '时延' },
  { prop: 'online_time', label: '最近在线' }
]

const deviceForm = [
  { prop: 'device_area', label: '区域' },
  { prop: 'device_type', label: '设备类型' },
  { prop: 'device_vendor', label: '厂商' },
  { prop: 'device_model', label: '型号' },
  { prop: 'device_sn', label: '序列号' },
  { prop: 'device_ip', label: 'IP地址' },
  { prop: 'device_location', label: '位置' },
  { prop: 'device_status', label: '状态' }
]

/** 时间列紧凑显示到分钟（悬停可看完整秒）；空值显示 - */
const shortDateTime = (value) => {
  const text = String(value || '').replace('T', ' ').trim()
  return text ? text.slice(0, 16) : '-'
}

/** 同步时间等列显示相对时间：刚刚 / N 分钟前 / N 小时前 / N 天前（超过 7 天显示日期） */
const relativeTimeText = (value) => {
  if (!value) return '-'
  const text = String(value).replace('T', ' ').trim()
  const ts = new Date(text.replace(' ', 'T')).getTime()
  if (!Number.isFinite(ts)) return text
  const diff = Math.max(0, Date.now() - ts)
  const minute = 60 * 1000
  const hour = 60 * minute
  const day = 24 * hour
  if (diff < minute) return '刚刚'
  if (diff < hour) return `${Math.floor(diff / minute)} 分钟前`
  if (diff < day) return `${Math.floor(diff / hour)} 小时前`
  if (diff < 7 * day) return `${Math.floor(diff / day)} 天前`
  return text.slice(0, 16)
}

/** 备份记录日期范围快捷选项（今天 / 昨天 / 近7天 / 近30天） */
const backupDayShortcuts = [
  { text: '今天', value: () => { const d = new Date(); return [d, d] } },
  { text: '昨天', value: () => { const d = new Date(); d.setDate(d.getDate() - 1); return [d, d] } },
  { text: '近 7 天', value: () => { const e = new Date(); const s = new Date(); s.setDate(s.getDate() - 6); return [s, e] } },
  { text: '近 30 天', value: () => { const e = new Date(); const s = new Date(); s.setDate(s.getDate() - 29); return [s, e] } }
]

// 资产使用状态配色：在用绿、临停黄、闲置灰、报废红
const ASSET_STATE_TAG = { in_use: 'success', suspended: 'warning', idle: 'info', scrapped: 'danger' }

// 批量探测：不勾选＝全部，勾选一台或多台＝只探测勾选的（后端 batch_ping 支持 ids）
const pingAction = {
  label: '批量探测',
  action: 'batch_ping',
  type: 'success',
  selectionOptional: true,
  // 每台设备默认发 3 个 ICMP 包，全量探测耗时比以前长，超时放宽
  timeout: 180000,
  successText: (data) =>
    data ? `探测完成：${data.online ?? 0}/${data.total ?? 0} 在线` : '探测完成'
}

export const resourceConfigs = {
  /* ---------------- 资产管理 ---------------- */
  assets: {
    title: '设备资产',
    exportable: true,
    importable: true,
    columns: [
      { prop: 'name', label: '资产名称', minWidth: 150, sortable: true },
      { prop: 'asset_type', label: '类型', type: 'tag', width: 160, sortable: true, orderField: 'type_order',
        tagType: 'primary', tagEffect: 'dark', tagSize: 'large', formatter: (row) => row.asset_type_display },
      { prop: 'asset_state', label: '资产状态', type: 'tag', width: 110, sortable: true,
        orderField: 'state_order',
        tagEffect: 'plain', tagType: (row) => ASSET_STATE_TAG[row.asset_state] || 'info',
        formatter: (row) => row.asset_state_display || '在用' },
      { prop: 'backup_exempt', label: '备份标签', type: 'tag', width: 100,
        tagEffect: 'light', tagType: (row) => (row.backup_exempt ? 'warning' : 'info'),
        formatter: (row) => (row.backup_exempt ? '免备份' : '-') },
      { prop: 'area', label: '区域', width: 120, sortable: true },
      { prop: 'vendor', label: '厂商', sortable: true },
      { prop: 'model', label: '型号', sortable: true },
      { prop: 'mgmt_ip', label: '管理IP', minWidth: 140, sortable: true },
      { prop: 'sn', label: '序列号', minWidth: 150, sortable: true },
      { prop: 'online', label: '在线', type: 'tag', width: 100, sortable: true, orderField: 'online_num',
        tagEffect: 'dark', tagSize: 'large', formatter: (row) => row.online_display },
      { prop: 'delay', label: '时延', width: 90, sortable: true, orderField: 'delay_num' },
      { prop: 'last_seen', label: '最近在线', minWidth: 160, sortable: true },
      { prop: 'remark', label: '备注', minWidth: 140, formatter: (row) => row.remark || '-' }
    ],
    searchFields: [
      // 后端 SearchFilter 会把文本字段拼成一个 search 参数，名称/IP/序列号/型号可一起模糊搜，
      // 所以搜索区只留一个「关键字」，5 个条件刚好排成一行
      { prop: 'keyword', label: '关键字', width: 210,
        placeholder: '名称 / IP / 序列号 / 型号 / MAC' },
      { prop: 'asset_type', label: '类型', type: 'select', width: 110 },
      { prop: 'asset_state', label: '资产状态', type: 'select', width: 110,
        // 写死选项：默认筛选值「在用」要立刻显示中文，不用等 options 接口回来
        options: [
          { label: '在用', value: 'in_use' },
          { label: '临停', value: 'suspended' },
          { label: '闲置', value: 'idle' },
          { label: '报废', value: 'scrapped' }
        ] },
      { prop: 'online', label: '在线状态', type: 'select', width: 110,
        options: [
          { label: '在线', value: 'online' },
          { label: '离线', value: 'offline' },
          { label: '未知', value: 'unknown' }
        ] },
      { prop: 'vendor', label: '厂商', type: 'select', width: 130 }
    ],
    formFields: [
      { prop: 'name', label: '资产名称', required: true, section: '基本信息',
        placeholder: '如 HQ-A-3F-Core-SW-01' },
      { prop: 'asset_type', label: '资产类型', type: 'select', required: true, section: '基本信息' },
      { prop: 'asset_state', label: '资产状态', type: 'select', section: '基本信息',
        tip: '临停 / 闲置 / 报废的设备保留在台账里，不参与自动巡检、SNMP 采集和离线告警' },
      { prop: 'area', label: '所属区域', required: true, section: '基本信息',
        placeholder: '如 总部·A座机房' },
      { prop: 'mgmt_ip', label: '管理IP', section: '基本信息',
        tip: '巡检 / 性能监控 / 配置备份都按这个地址执行；堆叠设备的多个成员可填同一个管理IP' },
      { prop: 'hostname', label: '主机名', section: '基本信息' },
      { prop: 'sn', label: '序列号', section: '基本信息',
        tip: '堆叠设备每个成员各填一行、各填自己的序列号；留空或"-"不参与导入查重' },
      { prop: 'vendor', label: '厂商', section: '基本信息' },
      { prop: 'model', label: '型号', section: '基本信息' },

      { prop: 'location', label: '物理位置', section: '接入位置与归属', wide: true,
        placeholder: '如 3F 弱电机房 A 机柜' },
      { prop: 'mac', label: 'MAC地址', section: '接入位置与归属' },
      { prop: 'switch_ip', label: '接入交换机IP', section: '接入位置与归属' },
      { prop: 'switch_port', label: '接入端口', section: '接入位置与归属' },
      { prop: 'ap_name', label: '关联AP', section: '接入位置与归属' },
      { prop: 'owner', label: '负责人', section: '接入位置与归属' },

      { prop: 'backup_exempt', label: '免配置备份标签', type: 'switch', section: '其他',
        tip: '开启后该设备打上「免备份」标签：定时备份会跳过，批量/单台备份也会跳过（也可在配置备份页直接标记）' },
      { prop: 'remark', label: '备注', type: 'textarea', section: '其他', wide: true }
    ],
    // 默认只显示在用设备，但按「在线状态」把离线的排到最前，不做过滤
    defaultQuery: { asset_state: 'in_use', ordering: 'offline_first,-id' },
    // 在线状态每分钟静默刷新一次；勾选/编辑/弹窗期间自动暂停
    autoRefresh: 60,
    rowDeleteConfirm: (row) => `确定删除资产「${escapeHtml(row.name)}」吗？`
      + `（${escapeHtml(row.mgmt_ip || '无管理IP')}）<br><br>`
      + '删除后该资产的巡检状态与配置备份记录会一并清除；'
      + '<b>历史巡检 / 备份日志按 IP 保留</b>，设备本身不受影响。<br>'
      + '如果只是设备下线或报废，建议把「资产状态」改为「报废」，台账和历史都能留着。',
    actions: [pingAction]
  },

  /* ---------------- 网络运维 ---------------- */
  device_info: {
    title: '设备信息',
    exportable: true,
    importable: true,
    columns: [
      { prop: 'area', label: '区域' },
      { prop: 'category', label: '类别' },
      { prop: 'attribute', label: '属性' },
      { prop: 'type', label: '类型' },
      { prop: 'vendor', label: '厂商' },
      { prop: 'model', label: '型号' },
      { prop: 'sn', label: '序列号' },
      { prop: 'ip', label: '管理地址' },
      { prop: 'hostname', label: '主机名' },
      { prop: 'status', label: '状态', type: 'tag' }
    ],
    formFields: [
      { prop: 'area', label: '区域' },
      { prop: 'category', label: '类别' },
      { prop: 'attribute', label: '属性' },
      { prop: 'type', label: '类型' },
      { prop: 'vendor', label: '厂商' },
      { prop: 'model', label: '型号' },
      { prop: 'sn', label: '序列号' },
      { prop: 'ip', label: '管理地址' },
      { prop: 'hostname', label: '主机名' },
      { prop: 'status', label: '状态' }
    ],
    actions: [pingAction, {
      label: '自动探测设置', action: 'probe_config', method: 'get',
      dialog: 'probe-config', type: 'success'
    }]
  },

  address_object: {
    title: '地址对象',
    exportable: true,
    columns: [
      { prop: 'ip', label: 'IP地址', minWidth: 150 },
      { prop: 'hostname', label: '主机名' },
      { prop: 'device_area', label: '所属区域' },
      { prop: 'device_type', label: '设备类型' },
      { prop: 'used_status', label: '启用状态', type: 'tag' },
      { prop: 'online_status', label: '在线状态', type: 'tag' },
      { prop: 'delay', label: '时延' },
      { prop: 'last_time', label: '最后在线' }
    ],
    formFields: [
      { prop: 'ip', label: 'IP地址' },
      { prop: 'hostname', label: '主机名' },
      { prop: 'used_status', label: '启用状态' },
      { prop: 'device', label: '设备序列号', tip: '填写设备信息中的序列号' }
    ],
    actions: [pingAction]
  },

  network_device: {
    title: '网络设备台账',
    exportable: true,
    importable: true,
    columns: deviceColumns,
    formFields: deviceForm,
    actions: [pingAction]
  },

  iot_device: {
    title: '物联网设备',
    exportable: true,
    importable: true,
    columns: deviceColumns,
    formFields: deviceForm,
    actions: [pingAction]
  },

  internet_line: {
    title: '外网线路',
    exportable: true,
    importable: true,
    columns: [
      { prop: 'location', label: '位置' },
      { prop: 'provider', label: '运营商' },
      { prop: 'bandwidth', label: '带宽' },
      { prop: 'number', label: '线路号' },
      { prop: 'ip_segment', label: '网段' },
      { prop: 'gateway', label: '网关' },
      { prop: 'local_ip', label: '本端互联IP' },
      { prop: 'delay', label: '时延' },
      { prop: 'status', label: '线路状态', type: 'tag' },
      { prop: 'contact', label: '联系人' }
    ],
    formFields: [
      { prop: 'location', label: '位置' },
      { prop: 'provider', label: '运营商' },
      { prop: 'bandwidth', label: '带宽' },
      { prop: 'number', label: '线路号' },
      { prop: 'ip_segment', label: '网段' },
      { prop: 'gateway', label: '网关' },
      { prop: 'ip_available', label: '可用IP' },
      { prop: 'local_ip', label: '本端互联IP' },
      { prop: 'contact', label: '联系人' },
      { prop: 'status', label: '线路状态' }
    ],
    actions: [pingAction]
  },

  system_link: {
    title: '系统链接',
    exportable: true,
    columns: [
      { prop: 'area', label: '区域' },
      { prop: 'type', label: '系统类型' },
      { prop: 'system', label: '系统名称' },
      { prop: 'link', label: '链接地址', type: 'link', minWidth: 220 },
      { prop: 'status', label: '网络状态', type: 'tag' }
    ],
    formFields: [
      { prop: 'area', label: '区域' },
      { prop: 'type', label: '系统类型' },
      { prop: 'system', label: '系统名称' },
      { prop: 'link', label: '链接地址' },
      { prop: 'status', label: '网络状态' }
    ],
    actions: [{ label: '刷新状态', action: 'refresh_status', method: 'put', type: 'success' }]
  },

  wangduan: {
    title: '网段管理',
    exportable: true,
    columns: [
      { prop: 'type', label: '办公区', type: 'tag', formatter: (row) => row.type_display },
      { prop: 'network', label: '网段地址', minWidth: 160 },
      { prop: 'name', label: '网段用途' },
      { prop: 'gateway', label: '网关' },
      { prop: 'vlan', label: 'VLAN' },
      { prop: 'device', label: '网段范围' }
    ],
    formFields: [
      { prop: 'type', label: '办公区', type: 'select' },
      { prop: 'network', label: '网段地址' },
      { prop: 'name', label: '网段用途' },
      { prop: 'gateway', label: '网关' },
      { prop: 'vlan', label: 'VLAN' },
      { prop: 'device', label: '网段范围' }
    ]
  },

  device_check: {
    title: '设备巡检',
    // 巡检对象由「设备管理」里的网络设备（交换机/路由器/防火墙/无线AC）自动带出，
    // 连通性巡检与 SNMP 性能指标（CPU/内存/温度）统一在这里，这里只做查看与巡检
    readonly: true,
    recordResource: 'device_check_log',
    recordTitle: '巡检记录',
    // 记录 Tab 用「按轮次」视图：每轮巡检一行，可看异常/无数据设备与具体原因
    recordRounds: true,
    recordColumns: [
      { prop: 'time', label: '采集时间', minWidth: 170 },
      { prop: 'asset_name', label: '资产' },
      { prop: 'ip', label: '管理IP', minWidth: 140 },
      { prop: 'delay', label: '时延' },
      { prop: 'status', label: '结论', type: 'tag' }
    ],
    exportable: true,
    // 巡检表展示全部设备，默认按异常程度排序：不可达/告警置顶，正常沉底
    defaultQuery: { ordering: 'status_order,id' },
    searchFields: [
      { prop: 'search', label: '关键字', width: 180,
        placeholder: '资产名称 / IP / 主机名' },
      { prop: 'problem', label: '范围', type: 'select', width: 110,
        options: [{ label: '全部设备', value: '' }, { label: '只看异常', value: 'true' }] },
      { prop: 'status', label: '状态', type: 'select', width: 120,
        options: [
          { label: '不可达', value: '不可达' },
          { label: '告警', value: '告警' },
          { label: '不正常', value: '不正常' },
          { label: '无数据', value: '无数据' },
          { label: '正常', value: '正常' }
        ] }
    ],
    columns: [
      { prop: 'asset_name', label: '资产', minWidth: 150 },
      { prop: 'asset_type_display', label: '类型', width: 110 },
      { prop: 'ip', label: '管理IP', minWidth: 140 },
      { prop: 'hostname', label: '主机名' },
      { prop: 'area', label: '区域' },
      { prop: 'delay', label: '时延', width: 90, sortable: true },
      { prop: 'uptime', label: '运行时间', width: 120, showOverflowTooltip: true },
      { prop: 'cpu', label: 'CPU', width: 90, sortable: true },
      { prop: 'memory', label: '内存', width: 90, sortable: true },
      { prop: 'temp', label: '温度', width: 90, sortable: true },
      { prop: 'status', label: '状态', type: 'tag', width: 100, sortable: true, tagEffect: 'dark', tagSize: 'default' },
      { prop: 'remark', label: '异常原因', minWidth: 150, showOverflowTooltip: true },
      { prop: 'snmp_time', label: 'SNMP采集时间', width: 165, sortable: true,
        formatter: (row) => (row.snmp_time || '').replace('T', ' ').slice(0, 19) || '未采集' }
    ],
    formFields: [
      { prop: 'address', label: '地址对象IP', tip: '填写地址对象中的 IP' },
      { prop: 'uptime', label: '运行时间' },
      { prop: 'cpu', label: 'CPU利用率' },
      { prop: 'memory', label: '内存利用率' },
      { prop: 'temp', label: '设备温度' },
      { prop: 'disk', label: '磁盘信息' },
      { prop: 'power', label: '电源状态' },
      { prop: 'fan', label: '风扇状态' },
      { prop: 'status', label: '设备状态' }
    ],
    actions: [
      // 不勾选＝巡检全部设备；勾选一台或多台＝只巡检勾选的这些
      {
        label: '开始巡检',
        action: 'batch_check',
        type: 'primary',
        selectionOptional: true,
        timeout: 180000,
        successText: (data) => {
          if (!data) return '巡检完成'
          const base = `巡检完成：${data.online ?? 0}/${data.total ?? 0} 正常`
          return data.skipped ? `${base}，跳过 ${data.skipped} 台非在用资产` : base
        }
      },
      { label: '巡检与采集设置', action: 'probe_config', method: 'get', dialog: 'probe-config', type: 'success' }
    ]
  },

  device_check_log: {
    title: '巡检记录',
    exportable: true,
    columns: [
      { prop: 'time', label: '采集时间', minWidth: 170 },
      { prop: 'ip', label: 'IP地址', minWidth: 140 },
      { prop: 'hostname', label: '主机名' },
      { prop: 'delay', label: '时延' },
      { prop: 'cpu', label: 'CPU' },
      { prop: 'memory', label: '内存' },
      { prop: 'status', label: '状态', type: 'tag' },
      { prop: 'remark', label: '异常原因', minWidth: 160, showOverflowTooltip: true }
    ],
    editable: false
  },

  alert_record: {
    title: '告警记录',
    exportable: true,
    columns: [
      { prop: 'time', label: '告警时间', minWidth: 170 },
      { prop: 'kind_display', label: '类型', width: 110 },
      { prop: 'level', label: '级别', type: 'tag', width: 90 },
      { prop: 'source_ip', label: '设备IP', minWidth: 130 },
      { prop: 'asset_name', label: '设备', minWidth: 140, showOverflowTooltip: true },
      { prop: 'title', label: '告警内容', minWidth: 220, showOverflowTooltip: true },
      { prop: 'channels', label: '通知渠道', width: 110 },
      { prop: 'resolved', label: '状态', width: 100, align: 'center',
        tagType: (row) => (row.resolved ? 'success' : 'danger'),
        formatter: (row) => (row.resolved ? `已恢复` : '未恢复'),
        type: 'tag' }
    ],
    editable: false
  },

  snmp_oid: {
    title: 'SNMP指标配置',
    exportable: true,
    columns: [
      { prop: 'name', label: '指标名称', minWidth: 150 },
      { prop: 'device_type', label: '适用设备', width: 110, type: 'tag', tagEffect: 'light',
        formatter: (row) => row.device_type_display || '通用' },
      { prop: 'key', label: '对应字段', width: 120, type: 'tag', formatter: (row) => row.key_display || row.key },
      { prop: 'oid', label: 'OID', minWidth: 260 },
      { prop: 'version', label: '版本', width: 90 },
      { prop: 'community', label: '团体字', minWidth: 130, formatter: (row) => row.community || '默认' },
      { prop: 'enabled', label: '启用', type: 'switch', width: 90 },
      { prop: 'description', label: '备注', minWidth: 150, formatter: (row) => row.description || '-' }
    ],
    formFields: [
      { prop: 'name', label: '指标名称', required: true, placeholder: '如 华为CPU利用率' },
      { prop: 'device_type', label: '适用设备', type: 'select',
        tip: '留空=通用指标；采集时按设备类型自动套用对应模板' },
      { prop: 'key', label: '对应字段', type: 'select', required: true,
        tip: '采集结果写入性能监控的哪一列' },
      { prop: 'oid', label: 'OID', required: true, placeholder: '如 1.3.6.1.4.1.9.2.1.58.0' },
      { prop: 'version', label: 'SNMP版本', type: 'select' },
      { prop: 'community', label: '团体字', tip: '留空使用系统默认（.env 的 SNMP_COMMUNITY）' },
      { prop: 'enabled', label: '启用', type: 'switch' },
      { prop: 'description', label: '备注', type: 'textarea' }
    ]
  },

  snmp_threshold: {
    title: 'SNMP告警阈值',
    exportable: false,
    columns: [
      { prop: 'key', label: '指标', width: 140, type: 'tag', formatter: (row) => row.key_display || row.key },
      { prop: 'warning', label: '告警阈值', width: 140,
        formatter: (row) => row.key === 'temp' ? `${row.warning}℃` : `${row.warning}%` },
      { prop: 'critical', label: '严重阈值', width: 140,
        formatter: (row) => row.key === 'temp' ? `${row.critical}℃` : `${row.critical}%` },
      { prop: 'description', label: '备注', minWidth: 200, formatter: (row) => row.description || '-' }
    ],
    formFields: [
      { prop: 'key', label: '指标', type: 'select', required: true,
        tip: 'CPU/内存按百分比、温度按摄氏度比较' },
      { prop: 'warning', label: '告警阈值', type: 'number', required: true,
        tip: '达到该值状态标「告警」；CPU/内存建议 75~85' },
      { prop: 'critical', label: '严重阈值', type: 'number', required: true,
        tip: '达到该值状态标「不正常」；CPU/内存建议 90，温度建议 70' },
      { prop: 'description', label: '备注', type: 'textarea' }
    ]
  },

  config_backup: {
    title: '配置备份',
    // 备份对象＝设备管理里的交换机/路由器/防火墙/无线AC，打开页面自动带出，不再手工登记
    readonly: true,
    // 行内按钮：查看配置 + 立即备份 + 标记/取消免备份，宽度不够会被裁掉
    actionWidth: 270,
    recordResource: 'config_backup_log',
    recordTitle: '备份记录',
    recordColumns: [
      { prop: 'time', label: '备份时间', type: 'datetime', minWidth: 170 },
      { prop: 'asset_name', label: '资产' },
      { prop: 'ip', label: '管理IP' },
      { prop: 'hostname', label: '主机名', minWidth: 140, showOverflowTooltip: true },
      { prop: 'filename', label: '配置文件名', minWidth: 200 },
      { prop: 'status', label: '结果', type: 'tag' }
    ],
    // 记录 Tab 支持按日期范围（含快捷今天/昨天/近7天）、结果、关键字筛选
    recordSearch: [
      { prop: 'time_range', label: '备份日期', type: 'daterange', width: 250,
        startParam: 'time_from', endParam: 'time_to', shortcuts: backupDayShortcuts },
      { prop: 'status', label: '结果', type: 'select', width: 120,
        options: [
          { label: '成功', value: '成功' },
          { label: '失败', value: '失败' }
        ] },
      { prop: 'keyword', label: '关键字', width: 200,
        placeholder: '资产 / IP / 主机名 / 文件名' }
    ],
    exportable: true,
    searchFields: [
      { prop: 'keyword', label: '关键字', width: 220,
        placeholder: '设备名称 / 主机名 / IP / 文件名' },
      { prop: 'status', label: '备份状态', type: 'select', width: 130,
        options: [
          { label: '成功', value: '成功' },
          { label: '失败', value: '失败' },
          { label: '排队中', value: '排队中' },
          { label: '备份中', value: '备份中' },
          { label: '免备份', value: '免备份' }
        ] }
    ],
    columns: [
      { prop: 'asset_name', label: '资产', minWidth: 160 },
      { prop: 'ip', label: '管理IP', width: 130 },
      { prop: 'filename', label: '配置文件名', minWidth: 200, showOverflowTooltip: true },
      { prop: 'status', label: '备份状态', type: 'tag', minWidth: 160 },
      { prop: 'backup_exempt', label: '备份标签', type: 'tag', width: 100,
        tagType: (row) => (row.backup_exempt ? 'warning' : 'info'),
        formatter: (row) => (row.backup_exempt ? '免备份' : '-') },
      { prop: 'update_datetime', label: '最后备份时间', type: 'datetime', width: 170 }
    ],
    // 后台每完成一台就写库，前端 5 秒刷新一次，几乎实时看到结果
    autoRefresh: 5,
    actions: [{
      label: '批量备份',
      action: 'batch_backup',
      type: 'primary',
      selectionOptional: true,
      timeout: 30000,
      successText: (data) =>
        data ? `已提交后台备份：${data.total ?? 0} 台，稍后自动刷新` : '已提交后台备份'
    }, {
      label: '标记免备份',
      action: 'batch_set_exempt',
      payload: { exempt: true },
      type: 'warning',
      needSelection: true,
      confirmText: '确定将选中的设备标记为「免备份」吗？标记后定时/批量/单台备份都会跳过这些设备。'
    }, {
      label: '取消免备份',
      action: 'batch_set_exempt',
      payload: { exempt: false },
      type: 'success',
      needSelection: true,
      confirmText: '确定取消选中设备的「免备份」标签吗？取消后下次备份将重新纳入。'
    }, {
      label: '备份设置', action: 'backup_config', method: 'get',
      dialog: 'backup-config', type: 'info'
    }],
    rowActions: [
      { label: '查看配置', action: 'content', dialog: 'backup-content', type: 'primary' },
      { label: '立即备份', action: 'backup_one', type: 'warning',
        when: (row) => !row.backup_exempt,
        confirmText: '确定立即备份这台设备的当前配置吗？' }
    ],
    // 备份记录 Tab 里可以查看每一次的历史文件，不只是最近一次
    recordRowActions: [
      { label: '查看配置', action: 'content', dialog: 'backup-content' }
    ]
  },

  config_backup_log: {
    title: '备份记录',
    exportable: true,
    columns: [
      { prop: 'time', label: '备份时间', minWidth: 170 },
      { prop: 'ip', label: 'IP地址' },
      { prop: 'hostname', label: '主机名' },
      { prop: 'filename', label: '配置文件名', minWidth: 200 },
      { prop: 'status', label: '结果', type: 'tag' }
    ],
    editable: false
  },

  port_search: {
    title: '端口搜索',
    exportable: true,
    columns: [
      { prop: 'type', label: '查找类型', width: 100 },
      { prop: 'ip_or_mac', label: '查找对象', minWidth: 160 },
      { prop: 'floor', label: '楼层' },
      { prop: 'mac', label: 'MAC地址', minWidth: 150 },
      { prop: 'hostname', label: '交换机名称', minWidth: 160 },
      { prop: 'ip', label: '交换机IP' },
      { prop: 'port', label: '交换机端口', minWidth: 130 },
      { prop: 'status', label: '查找结果', type: 'tag', minWidth: 160 }
    ],
    formFields: [
      { prop: 'type', label: '查找类型', type: 'select', required: true,
        options: [
          { label: 'IP 查找（网关 ARP → 交换机 FDB）', value: 'IP查找' },
          { label: 'MAC 查找（按楼层/名称定位 → FDB）', value: 'MAC查找' }
        ],
        tip: 'IP 查找会依次到该网段的 .6.1 / .6.21 / .6.22 网关查 MAC 再定位端口' },
      { prop: 'ip_or_mac', label: 'IP / MAC', required: true,
        placeholder: '如 192.0.2.98 或 00:11:22:33:44:55' },
      { prop: 'floor', label: '楼层', tip: 'MAC 查找时输入 3 或 3F 可只查名字含 3F 的交换机；留空默认全网交换机' }
    ]
  },

  wulian_taizhang: {
    title: '物联网台账',
    exportable: true,
    columns: [
      { prop: 'ip', label: 'IP地址', minWidth: 140 },
      { prop: 'hostname', label: '主机名' },
      { prop: 'device_mac', label: 'MAC地址' },
      { prop: 'switch_ip', label: '交换机IP' },
      { prop: 'switch_hostname', label: '交换机名称' },
      { prop: 'switch_port', label: '交换机端口' },
      { prop: 'status', label: '检测状态', type: 'tag' }
    ],
    formFields: [
      { prop: 'address', label: '地址对象IP' },
      { prop: 'device_mac', label: 'MAC地址' },
      { prop: 'switch_ip', label: '交换机IP' },
      { prop: 'switch_hostname', label: '交换机名称' },
      { prop: 'switch_port', label: '交换机端口' },
      { prop: 'status', label: '检测状态' }
    ],
    actions: [{ label: '按地址定位', action: 'arp_search', type: 'primary', needSelection: true }]
  },

  /* ---------------- 账号管理 ---------------- */
  supplier: {
    title: '供应商管理',
    exportable: true,
    columns: [
      { prop: 'name', label: '供应商' },
      { prop: 'distinguishedName', label: '组织单位', minWidth: 240 },
      { prop: 'vpnGroup', label: 'VPN组' },
      { prop: 'vpnGroupDN', label: 'VPN组架构', minWidth: 220 }
    ],
    formFields: [
      { prop: 'name', label: '供应商' },
      { prop: 'distinguishedName', label: '组织单位' },
      { prop: 'vpnGroup', label: 'VPN组' },
      { prop: 'vpnGroupDN', label: 'VPN组架构' }
    ],
    actions: [{ label: '从域控同步 OU 与 VPN 组', action: 'sync', method: 'get', type: 'success' }]
  },

  aduser_mgt: {
    title: '账号管理',
    exportable: true,
    // 列多，开启紧凑表格：缩小单元格间距/字号，一屏能展示全部列
    compact: true,
    // 列多但不是硬挤：全部列改用 minWidth，屏幕有富余时自动均分留白，不挤在一起
    columns: [
      { prop: 'account', label: '账号', minWidth: 128, showOverflowTooltip: true },
      { prop: 'username', label: '用户名', minWidth: 88, showOverflowTooltip: true },
      {
        // 密码有效期是本页最核心的信息，固定靠前并保证完整展示
        prop: 'pwd_expire_days',
        label: '密码有效期',
        minWidth: 104,
        type: 'tag',
        tagEffect: 'dark',
        tagSize: 'default',
        // >30 天绿、30 天内橙（即将到期）、15 天内红、已过期红、
        // 9999 永不过期绿、-9999 待首次改密橙
        tagType: (row) => {
          const d = row.pwd_expire_days
          if (d === null || d === undefined) return 'info'
          if (d === 9999) return 'success'
          if (d === -9999) return 'warning'
          if (d <= 15) return 'danger'
          if (d <= 30) return 'warning'
          return 'success'
        },
        // 文案尽量短，避免在 124px 里被截断
        formatter: (row) => {
          const d = row.pwd_expire_days
          if (d === null || d === undefined) return '-'
          if (d === 9999) return '永不过期'
          if (d === -9999) return '待首次改密'
          if (d < -365) return '已过期1年+'
          return d < 0 ? `已过期${-d}天` : `剩${d}天`
        }
      },
      { prop: 'org_path', label: '组织架构', minWidth: 128, showOverflowTooltip: true,
        formatter: (row) => row.org_path || '-' },
      { prop: 'haiwai_vpn', label: 'VPN', minWidth: 80, showOverflowTooltip: true,
        type: 'tag', tagEffect: 'dark',
        // VPN_Users 等已开通的账号用醒目的绿色，未开通保持灰色
        tagType: (row) => (row.haiwai_vpn ? 'success' : 'info'),
        formatter: (row) => row.haiwai_vpn || '未开通' },
      { prop: 'mobile', label: '电话', minWidth: 104 },
      { prop: 'email', label: '邮箱', minWidth: 136, showOverflowTooltip: true,
        formatter: (row) => row.email || '-' },
      { prop: 'account_status', label: '状态', minWidth: 68, type: 'tag' },
      // 时间列显示到分钟（悬停看完整时间）；同步时间显示「N 分钟前」等相对时间
      { prop: 'lockout_time', label: '锁定时间', minWidth: 136, sortable: true,
        formatter: (row) => shortDateTime(row.lockout_time),
        tooltip: (row) => row.lockout_time || '' },
      { prop: 'last_logon', label: '最近登录', minWidth: 136, sortable: true,
        formatter: (row) => shortDateTime(row.last_logon),
        tooltip: (row) => row.last_logon || '' },
      { prop: 'created_time', label: '创建时间', minWidth: 136, sortable: true,
        formatter: (row) => shortDateTime(row.created_time),
        tooltip: (row) => row.created_time || '' },
      { prop: 'sync_time', label: '同步时间', minWidth: 92, sortable: true,
        formatter: (row) => relativeTimeText(row.sync_time),
        tooltip: (row) => row.sync_time || '' }
    ],
    searchFields: [
      { prop: 'search', label: '搜索', width: 340,
        placeholder: '模糊搜索：账号 / 姓名 / 邮箱 / 手机号 / 组织架构' }
    ],
    editable: false,
    // 行操作按钮移到顶部工具条（选中一行后操作），避免行内链接按钮高低不齐
    actions: [
      { label: '重置密码', action: 'reset_password', method: 'post', type: 'primary',
        needSelection: true, dialog: 'password', timeout: 60000 },
      { label: '解锁账号', action: 'unlock', method: 'post', type: 'success',
        needSelection: true, timeout: 120000,
        confirmText: '将到域控清零锁定时间并立即解锁选中的账号（支持多选），确认继续？',
        successText: (data) => {
          if (!data) return '解锁完成'
          const msg = `已解锁 ${data.success ?? 0}/${data.total ?? 0} 个账号`
          return data.failed?.length ? `${msg}；失败 ${data.failed.length} 个` : msg
        } },
      { label: '从域控同步账号', action: 'sync', method: 'get', type: 'info' },
      // 密码到期邮件提醒：时间/档位/正文/发信服务器/测试邮箱全部页面可改，不写死在代码里
      { label: '邮件提醒设置', action: 'mail_config', method: 'get', dialog: 'aduser-mail',
        type: 'warning' }
    ]
  },

  aduser_create: {
    title: '账号创建',
    exportable: true,
    importable: true,
    actionWidth: 200,
    submitText: '创建账号',
    // 已建号的记录：数据已经落到域控，不再让改、不再让重试，删除时也要说清「只删记录」
    rowEditWhen: (row) => !adUserCreated(row),
    rowDeleteText: '删除记录',
    rowDeleteConfirm: (row) => (adUserCreated(row)
      ? `账号「${row.account}」已在域控创建成功。<br/>这里只删除本平台的这条记录（含初始密码），<b>不会删除域控里的账号</b>，该账号之后仍可正常登录。`
      : '该账号尚未创建成功，删除只移除这条记录，域控里没有任何变化。'),
    actions: [
      { label: '批量创建', dialog: 'aduser-batch', type: 'primary' },
      // 纯前端动作（client）：勾选后一键复制「姓名/账号/密码」，Tab 分隔可直接粘到 Excel
      { label: '复制账号密码', client: 'copy-accounts', type: 'success', needSelection: true },
      // 与「海外开通」同一个动作：建号只是加了 AD 安全组，aTrust 要等一次目录同步才认，
      // 建完号不用再切页面，在这里点一下即可；登录+下发要几十秒，超时放宽
      { label: '同步 aTrust 权限', action: 'sync_atrust', method: 'post', type: 'primary',
        timeout: 120000,
        successText: (data) => `aTrust 同步完成：${(data?.results || []).join('；') || '已触发'}` }
    ],
    columns: [
      { prop: 'company', label: '供应商OU' },
      { prop: 'name', label: '姓名' },
      { prop: 'account', label: '账号' },
      { prop: 'password', label: '初始密码', width: 150 },
      { prop: 'mobile', label: '移动电话' },
      { prop: 'expire', label: '有效期', width: 110,
        formatter: (row) => row.expire || '永久' },
      { prop: 'group', label: '安全组', minWidth: 160,
        formatter: (row) => (row.group || row.security_group || '默认').replace(/,/g, '、') },
      { prop: 'partner', label: '对接人' },
      { prop: 'status', label: '状态', type: 'tag' }
    ],
    formFields: [
      {
        prop: 'company', label: '供应商OU', type: 'select', filterable: true, wide: true,
        optionsFrom: { resource: 'supplier', labelKey: 'name', valueKey: 'name' },
        // 换 OU 时把已选的安全组清空，否则会把组加到别家 OU 的账号上
        clearOn: ['security_group'],
        tip: '下拉选择「供应商管理」里同步出来的供应商名；没有就先去供应商管理页点「从域控同步」'
      },
      { prop: 'name', label: '姓名' },
      { prop: 'account', label: '账号', tip: '留空则用手机号作账号；填了手机号就不用手写账号' },
      { prop: 'password', label: '初始密码', type: 'password',
        tip: '留空则自动生成 8 位复杂密码（大小写字母+数字+符号）；创建后密码明文保存在本条记录里，可在列表查看和导出' },
      { prop: 'mobile', label: '移动电话' },
      {
        prop: 'security_group', label: '安全组', type: 'select', filterable: true,
        multiple: true, wide: true,
        optionsFrom: { resource: 'supplier', labelKey: 'vpnGroup', valueKey: 'vpnGroup' },
        // 本 OU 的组排前面单独成组，其他供应商的组也能搜到（跨 OU 加组）
        filterBy: { prop: 'company', key: 'name' },
        tip: '可多选；勾完一个还能继续搜下一个。列表按本供应商的组优先，其他供应商的组也能选。留空则用该供应商的默认 VPN 组'
      },
      {
        prop: 'expire_months', label: '有效期', type: 'expire', dateProp: 'expire',
        options: [
          { label: '3 个月', value: 3 },
          { label: '6 个月', value: 6 },
          { label: '1 年', value: 12 },
          { label: '2 年', value: 24 }
        ],
        tip: '选 3/6 个月或直接指定到期日；两者都留空表示永久不过期'
      },
      { prop: 'partner', label: '对接人' }
    ],
    rowActions: [
      { label: '重试建号', action: 'submit', method: 'post', type: 'primary',
        // 只给没建成的记录：已建号的再提交会被域控判为账号已存在
        when: (row) => !adUserCreated(row),
        passwordTitle: '账号已创建', passwordPersisted: true,
        successTitle: '域账号创建成功，请立即交付密码',
        confirmText: '将按这条记录重新执行建号（失败重试），确认继续？' }
    ]
  },

  haiwai: {
    title: '海外开通',
    exportable: true,
    importable: false,
    columns: [
      { prop: 'sAMAccountName', label: '账号' },
      { prop: 'name', label: '用户名' },
      { prop: 'mail', label: '邮箱', minWidth: 180 },
      { prop: 'vpnGroup', label: '安全组' },
      { prop: 'status', label: '开通状态', type: 'tag', tagEffect: 'dark', width: 140,
        tagType: (row) => String(row.status || '').includes('已开通') ? 'success'
          : String(row.status || '').includes('待开通') ? 'warning' : 'info' },
      { prop: 'last_logon', label: '最近活跃时间', type: 'datetime', width: 170, sortable: true }
    ],
    formFields: [
      {
        prop: 'sAMAccountName',
        label: '域账号',
        type: 'select',
        wide: true,
        filterable: true,
        allowCreate: true,
        optionsFrom: { resource: 'aduser_mgt', labelKey: 'account', valueKey: 'account' },
        tip: '可搜索下拉（来源：账号管理），也可直接输入账号；确认后系统将到域控查找并加入海外安全组（VPN_Users）。删除某条记录时会把该账号移出此安全组，即回收海外访问权限'
      }
    ],
    actions: [
      { label: '同步 aTrust 权限', action: 'sync_atrust', method: 'post', type: 'primary',
        timeout: 120000,
        successText: (data) => `aTrust 同步完成：${(data?.results || []).join('；') || '已触发'}` }
    ]
  }
}

export function getConfig(key) {
  const config = resourceConfigs[key]
  if (config) return config
  return {
    title: key,
    columns: [],
    searchFields: [],
    formFields: []
  }
}
