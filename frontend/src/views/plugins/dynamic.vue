<template>
  <div class="page">
    <!-- 有历史记录的模块：当前状态与记录合并到一个页面，不再单独占菜单 -->
    <el-tabs v-if="config.recordResource" v-model="tab" class="page-tabs">
      <el-tab-pane :label="config.title" name="main" />
      <el-tab-pane :label="config.recordTitle || '历史记录'" name="record" />
    </el-tabs>

    <!-- 配置备份：状态总览（点一下即筛选主表），失败可一次看全 -->
    <div v-if="resourceKey === 'config_backup' && tab === 'main'" class="backup-bar">
      <span class="backup-bar-title">备份状态</span>
      <button
        class="backup-chip"
        :class="{ active: (backupStatus || '') === '' }"
        @click="filterBackupStatus('')"
      >全部 <b>{{ backupSummary.total }}</b></button>
      <button
        class="backup-chip ok"
        :class="{ active: backupStatus === '成功' }"
        @click="filterBackupStatus('成功')"
      >成功 <b>{{ backupSummary['成功'] || 0 }}</b></button>
      <button
        class="backup-chip fail"
        :class="{ active: backupStatus === '失败' }"
        @click="filterBackupStatus('失败')"
      >失败 <b>{{ backupSummary['失败'] || 0 }}</b></button>
      <button
        v-if="backupSummary['排队中']"
        class="backup-chip warn"
        :class="{ active: backupStatus === '排队中' }"
        @click="filterBackupStatus('排队中')"
      >排队中 <b>{{ backupSummary['排队中'] }}</b></button>
      <button
        v-if="backupSummary['备份中']"
        class="backup-chip warn"
        :class="{ active: backupStatus === '备份中' }"
        @click="filterBackupStatus('备份中')"
      >备份中 <b>{{ backupSummary['备份中'] }}</b></button>
      <button
        v-if="backupSummary['免备份']"
        class="backup-chip exempt"
        :class="{ active: backupStatus === '免备份' }"
        title="带「免备份」标签的设备不参与定时/批量/单台备份"
        @click="filterBackupStatus('免备份')"
      >免备份 <b>{{ backupSummary['免备份'] }}</b></button>
      <el-button
        v-if="backupSummary['失败']"
        link
        type="danger"
        class="backup-fail-btn"
        @click="backupFailVisible = true"
      >查看失败清单与原因（{{ backupSummary['失败'] }} 台）</el-button>
      <span class="backup-bar-tip">点击状态即可筛选下方设备，无需逐台查找</span>
    </div>

    <!-- 配置备份记录：按天汇总，点某天只看那天的记录，再自行筛选 -->
    <div v-else-if="resourceKey === 'config_backup' && tab === 'record'" class="backup-bar">
      <span class="backup-bar-title">按天查看</span>
      <button
        v-for="day in dailySummary"
        :key="day.date"
        class="backup-chip"
        :class="{ active: activeBackupDay === day.date, fail: day.failed && !day.success }"
        @click="selectBackupDay(day.date)"
      >
        {{ day.date.slice(5) }} <b>{{ day.total }}</b>
        <span v-if="day.failed" class="chip-sub">失败 {{ day.failed }}</span>
      </button>
      <span v-if="!dailySummary.length" class="backup-bar-tip">近 14 天暂无备份记录</span>
      <span v-else class="backup-bar-tip">点击某天即筛选；也可用上方日期范围 + 结果 / 关键字继续筛选</span>
    </div>

    <pro-table
      v-if="!config.recordResource || tab === 'main'"
      :key="resourceKey + '-main'"
      ref="tableRef"
      :resource="resourceKey"
      :title="config.title"
      :show-header="!config.recordResource"
      :columns="config.columns || []"
      :search-fields="config.searchFields || []"
      :form-fields="config.formFields || []"
      :rules="config.rules || {}"
      :readonly="config.readonly === true || config.editable === false"
      :importable="config.importable !== false"
      :default-query="config.defaultQuery || {}"
      :auto-refresh="config.autoRefresh || 0"
      :action-width-prop="config.actionWidth || 0"
      :submit-text="config.submitText || '确定'"
      :edit-when="config.rowEditWhen || null"
      :del-when="config.rowDeleteWhen || null"
      :del-text="config.rowDeleteText || '删除'"
      :del-confirm="config.rowDeleteConfirm || null"
      :compact="config.compact === true"
      :extra-actions="actions"
    >
      <template v-if="rowActions.length" #row-actions="{ row, reload }">
        <el-button
          v-for="rowAction in rowActions"
          v-show="showRowAction(rowAction, row)"
          :key="rowAction.label"
          link
          :type="rowAction.type || 'warning'"
          @click="runRowAction(rowAction, row, reload)"
        >
          {{ rowAction.label }}
        </el-button>
      </template>
    </pro-table>

    <!-- 巡检记录的轮次视图：每轮一行汇总，可看异常明细与原因 -->
    <device-rounds v-else-if="config.recordRounds" class="rounds-page" />

    <pro-table
      v-else
      :key="resourceKey + '-record'"
      ref="recordTableRef"
      :resource="config.recordResource"
      :title="config.recordTitle || '历史记录'"
      :columns="config.recordColumns || []"
      :search-fields="config.recordSearch || [{ prop: 'ip', label: '管理IP' }]"
      readonly
      :selectable="false"
      :importable="false"
      :show-header="false"
    >
      <template v-if="recordRowActions.length" #row-actions="{ row }">
        <el-button
          v-for="rowAction in recordRowActions"
          :key="rowAction.label"
          link
          type="primary"
          @click="runRecordRowAction(rowAction, row)"
        >{{ rowAction.label }}</el-button>
      </template>
    </pro-table>

    <!-- 备份失败清单：原因一次看全（无需逐台点开） -->
    <el-dialog v-model="backupFailVisible" title="备份失败清单" width="860px" destroy-on-close>
      <el-alert
        type="error"
        :closable="false"
        show-icon
        class="backup-fail-alert"
        :title="`当前共 ${backupSummary['失败'] || 0} 台设备备份失败，失败原因如下（按设备列出）`"
      />
      <div v-if="backupSummary.failed_reasons?.length" class="backup-reason-tags">
        <el-tag
          v-for="item in backupSummary.failed_reasons"
          :key="item.reason"
          type="danger"
          effect="plain"
          round
        >{{ item.reason }} × {{ item.count }}</el-tag>
      </div>
      <el-table :data="backupSummary.failed_items || []" size="small" border max-height="380">
        <el-table-column prop="asset_name" label="资产" min-width="160" show-overflow-tooltip />
        <el-table-column prop="ip" label="管理IP" width="130" />
        <el-table-column prop="vendor" label="厂商" width="90" />
        <el-table-column prop="reason" label="失败原因" min-width="260" show-overflow-tooltip />
        <el-table-column prop="update_datetime" label="最后备份时间" width="165">
          <template #default="{ row }">{{ String(row.update_datetime || '').replace('T', ' ').slice(0, 19) || '-' }}</template>
        </el-table-column>
      </el-table>
      <template #footer>
        <el-button @click="backupFailVisible = false">关闭</el-button>
        <el-button type="primary" @click="viewFailedInMain">回到主表只看失败</el-button>
      </template>
    </el-dialog>

    <!-- 备份文件内容：当前配置与历史备份共用一个查看弹窗 -->
    <el-dialog v-model="backupContentVisible" :title="`备份文件 · ${backupContent.filename}`"
      width="780px" destroy-on-close>
      <pre class="config-preview">{{ backupContent.content }}</pre>
      <template #footer>
        <el-button @click="backupContentVisible = false">关闭</el-button>
        <el-button type="primary" @click="downloadBackup">下载文件</el-button>
      </template>
    </el-dialog>

    <!-- 账号批量创建：统一 OU/安全组，粘贴「姓名 手机号」名单 -->
    <ad-user-batch-create v-model="batchVisible" @done="onBatchDone" />

    <!-- 重置密码：随机 / 手动二选一 -->
    <el-dialog v-model="pwdVisible" width="460px" destroy-on-close :close-on-click-modal="false">
      <template #header>
        <div class="pwd-head">
          <span class="pwd-head-title">重置密码</span>
          <span class="pwd-head-account">{{ pwdTarget.account || pwdTarget.username }}</span>
        </div>
      </template>
      <el-radio-group v-model="pwdMode" class="pwd-mode">
        <el-radio-button value="random">随机生成（推荐）</el-radio-button>
        <el-radio-button value="manual">手动输入</el-radio-button>
      </el-radio-group>
      <div v-if="pwdMode === 'manual'" class="pwd-field">
        <span class="pwd-label">新密码</span>
        <el-input
          v-model="pwdValue"
          type="password"
          show-password
          placeholder="至少 8 位，建议包含大小写字母、数字和符号"
        />
      </div>
      <el-alert
        type="info"
        :closable="false"
        show-icon
        class="pwd-note"
        title="新密码为 8 位，可直接使用、无需下次登录修改；只展示一次，请及时复制。若账号已被锁定，本次重置会一并解锁。"
      />
      <template #footer>
        <el-button @click="pwdVisible = false">取消</el-button>
        <el-button
          type="primary"
          :loading="pwdSaving"
          :disabled="pwdMode === 'manual' && pwdValue.length < 8"
          @click="confirmReset"
        >确定重置</el-button>
      </template>
    </el-dialog>

    <!-- 备份定时设置：页面可改，不用改代码/重启 -->
    <el-dialog v-model="backupVisible" title="备份设置" width="520px" destroy-on-close>
      <el-form label-width="110px">
        <el-form-item label="定时备份">
          <div class="switch-row">
            <el-switch v-model="backupCfg.enabled" />
            <el-tag :type="backupCfg.enabled ? 'success' : 'info'" effect="light" round class="switch-tag">
              <el-icon>
                <CircleCheck v-if="backupCfg.enabled" />
                <CircleClose v-else />
              </el-icon>
              {{ backupCfg.enabled ? '已开启' : '已关闭' }}
            </el-tag>
            <span class="switch-desc">{{ backupCfg.enabled ? '按下方规则自动备份' : '不会自动备份' }}</span>
          </div>
        </el-form-item>
        <el-form-item label="执行方式">
          <el-radio-group v-model="backupCfg.mode" :disabled="!backupCfg.enabled">
            <el-radio-button value="daily">每天</el-radio-button>
            <el-radio-button value="interval">每隔N天</el-radio-button>
            <el-radio-button value="weekly">每周</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="backupCfg.mode === 'interval'" label="间隔天数">
          <el-input-number v-model="backupCfg.interval_days" :min="1" :max="365"
            :disabled="!backupCfg.enabled" />
          <span style="margin-left: 8px">天执行一次</span>
        </el-form-item>
        <el-form-item v-if="backupCfg.mode === 'weekly'" label="执行星期">
          <el-checkbox-group v-model="backupWeekdays" :disabled="!backupCfg.enabled">
            <el-checkbox v-for="(name, index) in weekNames" :key="index" :value="String(index + 1)">
              周{{ name }}
            </el-checkbox>
          </el-checkbox-group>
        </el-form-item>
        <el-form-item label="备份时间">
          <el-time-picker v-model="backupTime" format="HH:mm" value-format="HH:mm"
            :disabled="!backupCfg.enabled" placeholder="选择执行时间" />
        </el-form-item>
        <el-form-item label="备份范围">
          <el-select v-model="backupCfg.scope" :disabled="!backupCfg.enabled" style="width: 100%">
            <el-option label="只在用设备" value="in_use" />
            <el-option label="全部设备" value="all" />
          </el-select>
        </el-form-item>
        <el-form-item label="保留天数">
          <el-input-number v-model="backupCfg.retention_days" :min="1" :max="365"
            :disabled="!backupCfg.enabled" />
          <span style="margin-left: 8px">天（过期配置与记录自动清理）</span>
        </el-form-item>
        <p class="pwd-tip">
          到点后由后台任务逐台 SSH 抓配置；单台失败自动重试 3 次，页面每 30 秒刷新结果。
          上次执行：{{ fmtTime(backupCfg.last_run) }}
        </p>
      </el-form>
      <template #footer>
        <el-button @click="backupVisible = false">取消</el-button>
        <el-button type="primary" :loading="backupSaving" @click="saveBackupConfig">保存</el-button>
      </template>
    </el-dialog>

    <!-- 重置结果：密码只显示一次，提供一键复制（HTTP 环境同样可用） -->
    <el-dialog v-model="pwdResultVisible" :title="pwdResult.title" width="460px"
      :close-on-click-modal="false" :show-close="false">
      <div class="pwd-result-account">账号 <b>{{ pwdResult.account }}</b></div>
      <div class="pwd-secret"><code>{{ pwdResult.password }}</code></div>
      <p class="pwd-tip">
        <template v-if="pwdResult.persisted">
          密码已明文保存在「账号创建」记录里，关闭后仍可在列表查看和导出。
        </template>
        <template v-else>
          密码只显示这一次，关闭后无法再次查看。可直接登录，无需再改一次密码。
        </template>
        {{ pwdCopied ? '已自动复制到剪贴板。' : '浏览器未允许自动复制，请点右下角按钮。' }}
      </p>
      <template #footer>
        <el-button @click="pwdResultVisible = false">关闭</el-button>
        <el-button type="primary" @click="copyAndClose">一键复制密码</el-button>
      </template>
    </el-dialog>

    <!-- 巡检与采集设置：ICMP 自动探测频率 + SNMP 采集频率 -->
    <el-dialog v-model="probeVisible" title="巡检与采集设置" width="560px" destroy-on-close>
      <el-form label-width="110px">
        <el-divider content-position="left">ICMP 连通性巡检</el-divider>
        <el-form-item label="自动巡检">
          <div class="switch-row">
            <el-switch v-model="probeCfg.enabled" />
            <el-tag :type="probeCfg.enabled ? 'success' : 'info'" effect="light" round class="switch-tag">
              <el-icon>
                <CircleCheck v-if="probeCfg.enabled" />
                <CircleClose v-else />
              </el-icon>
              {{ probeCfg.enabled ? '已开启' : '已关闭' }}
            </el-tag>
            <span class="switch-desc">
              {{ probeCfg.enabled ? `每 ${probeCfg.interval_minutes} 分钟自动巡检一轮` : '不会自动巡检，仅手动探测' }}
            </span>
          </div>
        </el-form-item>
        <el-form-item label="巡检间隔">
          <el-input-number
            v-model="probeCfg.interval_minutes"
            :min="5"
            :max="1440"
            :step="5"
            :disabled="!probeCfg.enabled"
          />
          <span style="margin-left: 8px">分钟</span>
        </el-form-item>
        <p class="pwd-tip">
          开启后按所选间隔对设备信息、网络设备台账、设备资产、物联网设备、外网线路
          自动执行 ICMP ping（与各页面的「批量探测」按钮相同），在线状态与时延直接回写设备列表。
          可填 5 ~ 1440 分钟。上次执行：{{ fmtTime(probeCfg.last_run) }}
        </p>

        <el-divider content-position="left">SNMP 性能采集</el-divider>
        <el-form-item label="采集间隔">
          <el-input-number v-model="collectCfg.interval_minutes" :min="1" :max="1440" :step="1" />
          <span style="margin-left: 8px">分钟</span>
        </el-form-item>
        <p class="pwd-tip">
          按「SNMP指标配置」里的模板采集 CPU / 内存 / 温度等指标，一轮全量约 1 分钟；
          可填 1 ~ 1440 分钟，保存后下一分钟生效，改频率不需要重启服务。
          数据超过 {{ collectCfg.fresh_minutes || 30 }} 分钟未更新即判「无数据」
          （间隔调大时保鲜期自动放宽到 3 轮）。上次采集：{{ fmtTime(collectCfg.last_run) }}
        </p>
      </el-form>
      <template #footer>
        <el-button @click="probeVisible = false">取消</el-button>
        <el-button type="primary" :loading="probeSaving" @click="saveProbeConfig">保存</el-button>
      </template>
    </el-dialog>

    <!-- 密码到期邮件提醒：时间、档位、正文、SMTP、测试邮箱全部页面可配 -->
    <el-dialog v-model="mailVisible" title="密码到期邮件提醒" width="720px" destroy-on-close
      top="6vh">
      <el-form label-width="120px">
        <el-form-item label="邮件提醒">
          <div class="switch-row">
            <el-switch v-model="mailCfg.enabled" />
            <el-tag :type="mailCfg.enabled ? 'success' : 'info'" effect="light" round class="switch-tag">
              <el-icon>
                <CircleCheck v-if="mailCfg.enabled" />
                <CircleClose v-else />
              </el-icon>
              {{ mailCfg.enabled ? '已开启' : '已关闭' }}
            </el-tag>
            <span class="switch-desc">
              {{ mailCfg.enabled
                ? `每天 ${mailCfg.send_time || '16:00'} 自动发一轮`
                : '不会自动发送，只能手动发测试' }}
            </span>
          </div>
        </el-form-item>

        <el-form-item label="发送时间">
          <el-time-picker v-model="mailCfg.send_time" format="HH:mm" value-format="HH:mm"
            placeholder="16:00" :disabled="!mailCfg.enabled" style="width: 160px" />
          <span style="margin-left: 8px; color: #94a3b8">每天到这个点发一轮，当天只发一次</span>
        </el-form-item>

        <el-form-item label="提醒档位">
          <el-select v-model="mailDays" multiple filterable allow-create default-first-option
            :reserve-keyword="false" placeholder="选择密码剩余天数" style="width: 100%">
            <el-option v-for="d in dayOptions" :key="d" :label="`剩 ${d} 天`" :value="d" />
          </el-select>
          <p class="pwd-tip">
            密码剩余天数正好命中这些档位时发提醒（与老平台一致：1 / 3 / 7 / 15 天）。
            只有「正好等于」才发，中间漏一天不会补发。
          </p>
        </el-form-item>

        <el-form-item label="提醒范围">
          <el-checkbox v-model="mailCfg.skip_never_expire">跳过密码永不过期的账号</el-checkbox>
          <el-checkbox v-model="mailCfg.only_enabled">只提醒启用中的账号</el-checkbox>
        </el-form-item>

        <el-divider content-position="left">邮件内容</el-divider>
        <el-form-item label="邮件标题">
          <el-input v-model="mailCfg.subject" placeholder="⚠️域账号/电脑账号密码过期提醒" />
        </el-form-item>
        <el-form-item label="自助改密地址">
          <el-input v-model="mailCfg.portal_url" placeholder="http://intranet.example.com/selfservice/" />
        </el-form-item>
        <el-form-item label="备用改密地址">
          <el-input v-model="mailCfg.backup_url" />
        </el-form-item>
        <el-form-item label="修改步骤链接">
          <el-input v-model="mailCfg.guide_url" placeholder="留空则正文不显示这一行" />
        </el-form-item>

        <el-divider content-position="left">发信服务器</el-divider>
        <el-form-item label="SMTP服务器">
          <el-input v-model="mailCfg.smtp_host" placeholder="smtp.feishu.cn" style="width: 260px" />
          <span style="margin: 0 8px">端口</span>
          <el-input-number v-model="mailCfg.smtp_port" :min="1" :max="65535" :controls="false"
            style="width: 110px" />
          <el-checkbox v-model="mailCfg.smtp_use_ssl" style="margin-left: 12px">SSL（465）</el-checkbox>
        </el-form-item>
        <el-form-item label="发件账号">
          <el-input v-model="mailCfg.smtp_user" placeholder="it-service@example.com" />
        </el-form-item>
        <el-form-item label="授权码">
          <el-input v-model="mailCfg.smtp_password" type="password" show-password
            placeholder="留空表示不修改" />
        </el-form-item>
        <el-form-item label="发件人显示名">
          <el-input v-model="mailCfg.sender_name" placeholder="IT服务台" style="width: 240px" />
        </el-form-item>

        <el-divider content-position="left">测试与名单</el-divider>
        <el-form-item label="测试收件邮箱">
          <el-input v-model="mailCfg.test_email" placeholder="填自己的邮箱，如 you@example.com"
            style="width: 300px" />
          <el-button type="primary" plain :loading="mailTesting" style="margin-left: 8px"
            @click="sendMailTest">发送测试邮件</el-button>
        </el-form-item>
        <el-form-item label="今日名单">
          <el-button :loading="mailPreviewing" @click="loadMailPreview">预览今天会发给谁</el-button>
          <span style="margin-left: 8px; color: #94a3b8">
            共 {{ mailPreview.count }} 个账号{{ mailPreview.sent_today ? '（今天已发过一轮）' : '' }}
          </span>
        </el-form-item>
        <el-table v-if="mailPreview.items.length" :data="mailPreview.items" size="small"
          max-height="200" border>
          <el-table-column prop="account" label="账号" width="150" />
          <el-table-column prop="username" label="姓名" width="110" />
          <el-table-column prop="email" label="收件邮箱" min-width="200" show-overflow-tooltip />
          <el-table-column prop="days" label="剩余" width="80" align="center">
            <template #default="{ row }">{{ row.days }} 天</template>
          </el-table-column>
        </el-table>
        <p class="pwd-tip">
          上次执行：{{ fmtTime(mailCfg.last_run_at) }}
          <template v-if="mailCfg.last_result"> · {{ mailCfg.last_result }}</template>
        </p>
      </el-form>
      <template #footer>
        <el-button @click="mailVisible = false">取消</el-button>
        <el-button type="primary" :loading="mailSaving" @click="saveMailConfig(false)">保存</el-button>
        <el-button type="success" :loading="mailSaving" @click="saveMailConfig(true)">
          保存并立即发送一轮
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
/**
 * 通用业务页：所有业务模块共用这一个组件，靠 route.meta.resourceKey 取配置。
 *
 * 支持两类页面：
 * 1. 纯 CRUD（设备资产、账号等）
 * 2. CRUD + 历史记录（巡检 / 性能监控 / 配置备份）——记录用 Tab 切，不单独占菜单
 */
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import ProTable from '@/components/ProTable/index.vue'
import DeviceRounds from '@/views/device_check/rounds.vue'
import AdUserBatchCreate from '@/views/plugins/aduser_batch_create.vue'
import { crud } from '@/api'
import { copyText as copyToClipboard, toTableText } from '@/utils/clipboard'
import { getConfig } from '@/config/resources'

const route = useRoute()
const tableRef = ref()
const recordTableRef = ref()
const tab = ref('main')

const resourceKey = computed(() => {
  if (route.meta?.resourceKey) return route.meta.resourceKey
  return route.path.split('/').filter(Boolean).pop() || ''
})
const config = computed(() => getConfig(resourceKey.value))
const api = computed(() => crud(resourceKey.value))

const actions = computed(() =>
  (config.value.actions || []).map((item) => ({
    ...item,
    handler: (selection, reload) => runBulkAction(item, selection, reload)
  }))
)

const rowActions = computed(() => config.value.rowActions || [])
const recordRowActions = computed(() => config.value.recordRowActions || [])

/** 行内动作按行状态显示：已建号的记录不再给「重试建号」 */
function showRowAction(item, row) {
  if (typeof item.when !== 'function') return true
  try {
    return Boolean(item.when(row))
  } catch (error) {
    return true
  }
}
// 账号创建等模块的批量弹窗（统一选 OU/安全组 + 粘贴名单）
const batchVisible = ref(false)

function refreshMain() {
  tableRef.value?.reload()
}

/**
 * 批量建号完成：刷新列表并自动勾选刚建好的账号，用户可以直接点「复制账号密码」。
 * 复用的老记录可能不在第一页，勾不到的会在提示里说明。
 */
async function onBatchDone(accounts) {
  const list = Array.isArray(accounts) ? accounts.filter(Boolean) : []
  if (!list.length) {
    refreshMain()
    return
  }
  const count = await tableRef.value?.selectByKeys?.(list)
  if (count) {
    ElMessage.success(`已选中 ${count} 个刚创建成功的账号，点「复制账号密码」即可取用`)
  } else {
    ElMessage.info('账号已创建成功；当前列表页没有这些记录（或已被筛选条件过滤），可搜索后再勾选')
  }
}

/** 一键复制所选账号的姓名/账号/密码：Tab 分隔，粘到 Excel 里就是表格 */
async function copySelectedAccounts(selection) {
  const rows = selection || []
  if (!rows.length) {
    ElMessage.warning('请先勾选要复制的账号')
    return
  }
  const text = toTableText(
    ['姓名', '账号', '密码'],
    rows.map((row) => [row.name || '', row.account || '', row.password || ''])
  )
  const done = await copyToClipboard(text)
  ElMessage[done ? 'success' : 'warning'](
    done ? `已复制 ${rows.length} 条（姓名/账号/密码），可直接粘贴到 Excel` : '复制失败，请手动选择'
  )
}

async function confirmIfNeeded(item, count) {
  if (item.confirm === false) return true
  // 可勾选范围的动作：不勾选＝全部，勾了＝只跑勾选的，确认文案要说清范围
  const scope = count === '全部' ? '全部数据（未勾选任何记录）' : `选中的 ${count} 条数据`
  const text = item.confirmText || `确定对${scope}执行「${item.label}」吗？`
  await ElMessageBox.confirm(text, '提示', { type: 'warning' })
  return true
}

function successMessage(item, data) {
  if (typeof item.successText === 'function') return item.successText(data) || '操作完成'
  return item.successText || '操作完成'
}

async function runBulkAction(item, selection, reload) {
  // 纯前端动作：复制所选账号的姓名/账号/密码，不调接口
  if (item.client === 'copy-accounts') {
    copySelectedAccounts(selection)
    return
  }
  // 打开独立弹窗的批量动作：不勾选任何记录也能用
  if (item.dialog === 'aduser-batch') {
    batchVisible.value = true
    return
  }
  // 自动探测设置：打开配置弹窗，不走确认/执行流程
  if (item.dialog === 'probe-config') {
    openProbeDialog()
    return
  }
  if (item.dialog === 'backup-config') {
    openBackupDialog()
    return
  }
  // 密码到期邮件提醒设置：同样只开弹窗，不触发接口执行
  if (item.dialog === 'aduser-mail') {
    openMailDialog()
    return
  }
  // 「重置密码」类：从工具条触发，只能针对单个账号（弹窗选随机/手动输入）
  if (item.dialog === 'password') {
    if (selection.length !== 1) {
      ElMessage.warning('请先勾选一条账号（重置密码只能针对单个账号）')
      return
    }
    openPasswordDialog(selection[0], item, reload)
    return
  }
  // selectionOptional：勾选不强制，不勾＝全部、勾了就只跑勾选的（如「开始巡检」）
  const rangeAction = item.needSelection || item.selectionOptional
  const ids = rangeAction ? selection.map((row) => row.id) : []
  if (item.needSelection && !ids.length) {
    ElMessage.warning('请先选择数据')
    return
  }
  try {
    await confirmIfNeeded(item, ids.length || '全部')
  } catch (error) {
    return
  }
  const data = await api.value.action(item.action,
    { ...(item.payload || {}), ...(ids.length ? { ids } : {}) },
    item.method || 'post', item.timeout ? { timeout: item.timeout } : {})
  ElMessage.success(successMessage(item, data))
  reload()
  loadBackupSummary()
}

async function runRowAction(item, row, reload) {
  // 「重置密码」类：弹窗选随机 / 手动输入
  if (item.dialog === 'password') {
    openPasswordDialog(row, item, reload)
    return
  }
  if (item.dialog === 'backup-content') {
    openBackupContent(row, api.value)
    return
  }
  try {
    await confirmIfNeeded(item, 1)
  } catch (error) {
    return
  }
  const payload = { ...row, ...(item.payload || {}) }
  const data = await api.value.action(item.action, payload, item.method || 'post',
    item.timeout ? { timeout: item.timeout } : {})
  if (data?.password) {
    pwdResult.title = data.success === false
      ? '账号创建未完成'
      : (item.passwordTitle || '密码已重置')
    pwdResult.persisted = Boolean(item.passwordPersisted)
    pwdResult.account = data.account || row.account || row.username || ''
    pwdResult.password = data.password
    pwdResultVisible.value = true
    pwdCopied.value = await copyText(data.password)
    if (data.success === false) ElMessage.error(data.message || '创建未完成')
    else ElMessage.success(data.message || '操作完成')
    reload()
    loadBackupSummary()
    return
  }
  if (data?.success === false) {
    ElMessage.error(data.message || '操作失败')
    reload()
    return
  }
  ElMessage.success(data?.message || '操作完成')
  reload()
  loadBackupSummary()
}

// ---- 配置备份：状态总览 + 按天汇总 ----
const backupFailVisible = ref(false)
const backupSummary = reactive({
  total: 0, 成功: 0, 失败: 0, 排队中: 0, 备份中: 0, 未备份: 0, 免备份: 0,
  failed_items: [], failed_reasons: []
})
const dailySummary = ref([])
// 当前生效的筛选从子表 query 读，保证下拉/重置/点统计条永远一致
const backupStatus = computed(() => tableRef.value?.query?.status || '')
const activeBackupDay = computed(() => {
  const range = recordTableRef.value?.query?.time_range
  return Array.isArray(range) && range[0] && range[0] === range[1] ? range[0] : ''
})

async function loadBackupSummary() {
  if (resourceKey.value !== 'config_backup') return
  try {
    const data = await api.value.get('summary')
    if (data) Object.assign(backupSummary, data)
  } catch (error) {
    // 统计条失败不影响主表使用，静默跳过
  }
}

async function loadDailySummary() {
  if (resourceKey.value !== 'config_backup') return
  try {
    const data = await crud('config_backup_log').get('daily_summary', { days: 14 })
    dailySummary.value = data?.days || []
  } catch (error) {
    dailySummary.value = []
  }
}

function filterBackupStatus(status) {
  tableRef.value?.setQuery({ status: status || '' })
}

function selectBackupDay(date) {
  const current = recordTableRef.value?.query?.time_range
  // 再点一次同一天取消日期筛选，回到全部记录
  const same = Array.isArray(current) && current[0] === date && current[1] === date
  recordTableRef.value?.setQuery({ time_range: same ? null : [date, date] })
}

function viewFailedInMain() {
  backupFailVisible.value = false
  tab.value = 'main'
  filterBackupStatus('失败')
}

let backupTimer = null

watch(tab, (value) => {
  if (resourceKey.value !== 'config_backup') return
  loadBackupSummary()
  if (value === 'record') loadDailySummary()
})
watch(resourceKey, () => {
  if (resourceKey.value === 'config_backup') {
    loadBackupSummary()
    if (tab.value === 'record') loadDailySummary()
  }
})
onMounted(() => {
  if (resourceKey.value === 'config_backup') {
    loadBackupSummary()
    if (tab.value === 'record') loadDailySummary()
    backupTimer = window.setInterval(() => {
      if (document.hidden) return
      loadBackupSummary()
      if (tab.value === 'record') loadDailySummary()
    }, 5000)
  }
})
onUnmounted(() => {
  if (backupTimer) window.clearInterval(backupTimer)
})

// 巡检与采集设置弹窗（ICMP 自动探测 + SNMP 采集频率）----
const probeVisible = ref(false)
const probeSaving = ref(false)
const probeCfg = reactive({ enabled: false, interval_minutes: 60, last_run: '' })
const collectCfg = reactive({ interval_minutes: 5, last_run: '', fresh_minutes: 30 })

function fmtTime(value) {
  if (!value) return '从未执行'
  return String(value).replace('T', ' ').slice(0, 19)
}

async function openProbeDialog() {
  probeVisible.value = true
  // 两份配置相互独立，任一失败不影响另一份的展示
  const [probe, collect] = await Promise.allSettled([
    api.value.get('probe_config'),
    api.value.get('collect_config')
  ])
  if (probe.status === 'fulfilled' && probe.value) Object.assign(probeCfg, probe.value)
  if (collect.status === 'fulfilled' && collect.value) Object.assign(collectCfg, collect.value)
}

async function saveProbeConfig() {
  probeSaving.value = true
  try {
    const [probe, collect] = await Promise.all([
      api.value.action('set_probe_config', {
        enabled: probeCfg.enabled,
        interval_minutes: probeCfg.interval_minutes
      }),
      api.value.action('set_collect_config', {
        interval_minutes: collectCfg.interval_minutes
      })
    ])
    ElMessage.success(collect?.msg || probe?.msg || '已保存')
    probeVisible.value = false
  } finally {
    probeSaving.value = false
  }
}

// ---- 密码到期邮件提醒设置（时间 / 档位 / 正文 / SMTP / 测试邮箱全部页面可配）----
const mailVisible = ref(false)
const mailSaving = ref(false)
const mailTesting = ref(false)
const mailPreviewing = ref(false)
const mailDays = ref([1, 3, 7, 15])
const dayOptions = [1, 2, 3, 5, 7, 10, 15, 30]
const mailCfg = reactive({
  enabled: false,
  send_time: '16:00',
  subject: '',
  portal_url: '',
  backup_url: '',
  guide_url: '',
  smtp_host: 'smtp.example.com',
  smtp_port: 587,
  smtp_user: '',
  smtp_password: '',
  smtp_use_ssl: false,
  sender_name: 'IT服务台',
  test_email: '',
  skip_never_expire: true,
  only_enabled: true,
  last_run_at: '',
  last_result: '',
  sent_today: false
})
const mailPreview = reactive({ count: 0, items: [], sent_today: false })

async function openMailDialog() {
  mailVisible.value = true
  mailPreview.count = 0
  mailPreview.items = []
  try {
    const data = await api.value.get('mail_config')
    if (data) Object.assign(mailCfg, data)
    mailDays.value = String(mailCfg.days_ladder || '1,3,7,15')
      .split(',')
      .map((v) => Number(v.trim()))
      .filter((v) => Number.isFinite(v))
  } catch (error) {
    ElMessage.error(error?.message || '读取邮件提醒配置失败')
  }
}

async function saveMailConfig(alsoSend) {
  if (!mailDays.value.length) {
    ElMessage.warning('提醒档位至少要选一个天数')
    return
  }
  mailSaving.value = true
  try {
    await api.value.action('set_mail_config', {
      ...mailCfg,
      days_ladder: mailDays.value.join(',')
    })
    if (!alsoSend) {
      ElMessage.success('邮件提醒配置已保存')
      mailVisible.value = false
      return
    }
    const preview = await api.value.get('mail_preview')
    const count = preview?.count || 0
    try {
      await ElMessageBox.confirm(
        count
          ? `将按当前名单立即给 ${count} 个账号发提醒，确认发送？`
          : '按当前配置今天没有命中档位的账号，仍要继续吗？',
        '立即发送提醒',
        { type: 'warning', confirmButtonText: '发送', cancelButtonText: '取消' }
      )
    } catch (error) {
      ElMessage.info('配置已保存，未发送')
      return
    }
    const result = await api.value.action('mail_send', {})
    const sent = result?.sent ?? 0
    const total = result?.total ?? 0
    ElMessage.success(`已发送：成功 ${sent} / 共 ${total}`)
    await openMailDialog()
  } finally {
    mailSaving.value = false
  }
}

async function sendMailTest() {
  const to = String(mailCfg.test_email || '').trim()
  if (!to.includes('@')) {
    ElMessage.warning('请先填写测试收件邮箱')
    return
  }
  mailTesting.value = true
  try {
    const result = await api.value.action('mail_test', { to })
    ElMessage.success(`测试邮件已发送至 ${result?.to || to}`)
  } finally {
    mailTesting.value = false
  }
}

async function loadMailPreview() {
  mailPreviewing.value = true
  try {
    const data = await api.value.get('mail_preview')
    if (data) {
      mailPreview.count = data.count || 0
      mailPreview.items = data.items || []
      mailPreview.sent_today = Boolean(data.sent_today)
    }
    if (!mailPreview.count) ElMessage.info('按当前配置，今天没有需要提醒的账号')
  } finally {
    mailPreviewing.value = false
  }
}

// ---- 备份文件内容查看 / 下载 ----
const backupContentVisible = ref(false)
const backupContent = reactive({ filename: '', content: '' })

async function openBackupContent(row, apiObj) {
  const data = await apiObj.action('content', { id: row.id })
  backupContent.filename = data?.filename || row.filename || 'backup.txt'
  backupContent.content = data?.content || ''
  backupContentVisible.value = true
}

function runRecordRowAction(item, row) {
  if (item.dialog === 'backup-content') {
    openBackupContent(row, crud(config.value.recordResource))
  }
}

function downloadBackup() {
  const blob = new Blob([backupContent.content], { type: 'text/plain;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = backupContent.filename
  link.click()
  URL.revokeObjectURL(url)
}

// ---- 备份定时设置弹窗 ----
const backupVisible = ref(false)
const backupSaving = ref(false)
const backupTime = ref('02:00')
const backupWeekdays = ref(['1'])
const weekNames = ['一', '二', '三', '四', '五', '六', '日']
const backupCfg = reactive({
  enabled: false, mode: 'daily', interval_days: 3, weekdays: '1',
  hour: 2, minute: 0, scope: 'in_use', retention_days: 30, last_run: ''
})

async function openBackupDialog() {
  backupVisible.value = true
  const data = await api.value.get('backup_config').catch(() => null)
  if (!data) return
  Object.assign(backupCfg, data)
  backupWeekdays.value = String(data.weekdays || '1').split(',').map((v) => v.trim()).filter(Boolean)
  backupTime.value = `${String(data.hour ?? 2).padStart(2, '0')}:${String(data.minute ?? 0).padStart(2, '0')}`
}

async function saveBackupConfig() {
  backupSaving.value = true
  try {
    const [hour, minute] = (backupTime.value || '02:00').split(':')
    await api.value.action('set_backup_config', {
      enabled: backupCfg.enabled,
      mode: backupCfg.mode,
      interval_days: backupCfg.interval_days,
      weekdays: backupWeekdays.value.join(',') || '1',
      hour: Number(hour),
      minute: Number(minute),
      scope: backupCfg.scope,
      retention_days: backupCfg.retention_days
    })
    ElMessage.success('备份设置已保存')
    backupVisible.value = false
  } finally {
    backupSaving.value = false
  }
}

// ---- 重置密码弹窗状态 ----
const pwdVisible = ref(false)
const pwdMode = ref('random')
const pwdValue = ref('')
const pwdSaving = ref(false)
const pwdTarget = ref({})
const pwdItem = ref(null)
const pwdReload = ref(null)

// 重置结果（明文密码只在内存里停留到弹窗关闭）
const pwdResultVisible = ref(false)
const pwdResult = reactive({ title: '密码已重置', account: '', password: '', persisted: false })
const pwdCopied = ref(false)

function openPasswordDialog(row, item, reload) {
  pwdTarget.value = row
  pwdItem.value = item
  pwdReload.value = reload
  pwdMode.value = 'random'
  pwdValue.value = ''
  pwdSaving.value = false
  pwdVisible.value = true
}

/** 复制文本：优先 Clipboard API（HTTPS/localhost），HTTP 环境回退到 execCommand。 */
async function copyText(text) {
  if (navigator.clipboard && window.isSecureContext) {
    try {
      await navigator.clipboard.writeText(text)
      return true
    } catch (error) {
      // 权限被拒时继续走回退方案
    }
  }
  try {
    const area = document.createElement('textarea')
    area.value = text
    area.setAttribute('readonly', '')
    area.style.position = 'fixed'
    area.style.top = '-1000px'
    document.body.appendChild(area)
    area.select()
    area.setSelectionRange(0, text.length)
    const ok = document.execCommand('copy')
    document.body.removeChild(area)
    return ok
  } catch (error) {
    return false
  }
}

async function copyPassword(showMessage = false) {
  pwdCopied.value = await copyText(pwdResult.password)
  if (pwdCopied.value) {
    if (showMessage) ElMessage.success('密码已复制')
  } else {
    ElMessage.warning('复制失败，请手动选中密码复制')
  }
  return pwdCopied.value
}

async function copyAndClose() {
  await copyPassword(false)
  if (pwdCopied.value) ElMessage.success('新密码已复制')
  pwdResultVisible.value = false
}

async function confirmReset() {
  if (pwdSaving.value) return
  if (pwdMode.value === 'manual' && (pwdValue.value || '').length < 8) {
    ElMessage.warning('手动密码至少 8 位')
    return
  }
  pwdSaving.value = true
  try {
    const payload = {
      ...pwdTarget.value,
      mode: pwdMode.value,
      password: pwdMode.value === 'manual' ? pwdValue.value : undefined
    }
    const data = await api.value.action(
      pwdItem.value.action,
      payload,
      pwdItem.value.method || 'post',
      { timeout: pwdItem.value.timeout || 60000 }   // 改域密码要等 LDAPS，20s 默认超时会误报失败
    )
    pwdVisible.value = false
    pwdReload.value?.()
    if (data?.password) {
      pwdResult.account = data.account || pwdTarget.value.account || ''
      pwdResult.password = data.password
      pwdResultVisible.value = true
      pwdCopied.value = await copyText(data.password)
    } else {
      ElMessage.success('密码已重置')
    }
  } finally {
    // 无论成功失败都必须停止转圈：之前把 ElMessageBox.alert 也放在 try 里，
    // 弹窗未关闭前 finally 不执行，按钮就一直转
    pwdSaving.value = false
  }
}
</script>

<style scoped>
.page { height: calc(100vh - 88px); display: flex; flex-direction: column; }
.page-tabs {
  background: #fff;
  border-radius: 6px;
  padding: 0 14px;
  margin-bottom: 10px;
  flex: 0 0 auto;
}
.page > :deep(.pro-table) { flex: 1 1 auto; min-height: 0; }
.config-preview {
  max-height: 60vh;
  overflow: auto;
  margin: 0;
  padding: 14px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  font: 12px/1.6 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  color: #1e293b;
  white-space: pre;
}
.pwd-head { display: flex; align-items: baseline; gap: 8px; }
.pwd-head-title { font-size: 16px; font-weight: 600; color: #0f172a; }
.pwd-head-account { font-size: 13px; color: #64748b; }
.pwd-mode { display: flex; width: 100%; margin-bottom: 16px; }
.pwd-mode :deep(.el-radio-button) { flex: 1; }
.pwd-mode :deep(.el-radio-button__inner) { width: 100%; }
.pwd-field { margin-bottom: 14px; }
.pwd-label { display: block; margin-bottom: 6px; font-size: 13px; color: #475569; }
.pwd-note { margin-top: 2px; }
.pwd-result-account { font-size: 14px; color: #475569; margin-bottom: 10px; }
.pwd-result-account b { color: #0f172a; margin-left: 4px; }
.pwd-secret {
  padding: 12px 14px;
  background: #f8fafc;
  border: 1px dashed #cbd5e1;
  border-radius: 8px;
  user-select: all;
}
.pwd-secret code {
  flex: 1;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 16px;
  letter-spacing: 0.5px;
  color: #0f172a;
  word-break: break-all;
}
.pwd-tip { margin: 10px 0 0; font-size: 12px; color: #94a3b8; line-height: 1.6; }
/* 开关右侧的状态标签：纯文字「开启/关闭」太弱，用图标 + 颜色区分当前状态 */
.switch-row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.switch-tag { display: inline-flex; align-items: center; gap: 4px; }
.switch-tag :deep(.el-icon) { font-size: 14px; }
.switch-desc { font-size: 12px; color: #94a3b8; }
.rounds-page { height: 100%; background: #fff; border-radius: 6px; padding: 12px; box-sizing: border-box; }
/* ---- 配置备份状态条 / 按天条 ---- */
.backup-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  background: #fff;
  border-radius: 6px;
  padding: 10px 14px;
  margin-bottom: 10px;
  flex: 0 0 auto;
}
.backup-bar-title { font-size: 13px; font-weight: 600; color: #334155; margin-right: 4px; }
.backup-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 4px 12px;
  border-radius: 14px;
  border: 1px solid #e2e8f0;
  background: #f8fafc;
  color: #475569;
  font-size: 12px;
  cursor: pointer;
  transition: all 0.15s;
}
.backup-chip b { font-weight: 700; color: #0f172a; }
.backup-chip:hover { border-color: #94a3b8; }
.backup-chip.active { border-color: #409eff; background: #ecf5ff; color: #409eff; }
.backup-chip.active b { color: #409eff; }
.backup-chip.ok b { color: #16a34a; }
.backup-chip.fail b { color: #dc2626; }
.backup-chip.fail.active { border-color: #dc2626; background: #fef2f2; color: #dc2626; }
.backup-chip.fail.active b { color: #dc2626; }
.backup-chip.warn b { color: #d97706; }
.backup-chip.exempt { border-style: dashed; }
.backup-chip.exempt b { color: #64748b; }
.chip-sub { margin-left: 4px; color: #dc2626; font-size: 11px; }
.backup-fail-btn { margin-left: 2px; padding: 0; }
.backup-bar-tip { margin-left: auto; font-size: 12px; color: #94a3b8; }
.backup-fail-alert { margin-bottom: 10px; }
.backup-reason-tags { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }
</style>
