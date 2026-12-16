import { createApp } from 'vue'
import { createPinia } from 'pinia'
import {
  ArrowDown,
  ArrowRight,
  Avatar,
  Bell,
  BellFilled,
  Box,
  CircleCheck,
  CircleClose,
  Collection,
  Connection,
  Cpu,
  DataBoard,
  DataLine,
  Delete,
  Document,
  Download,
  Expand,
  Files,
  Fold,
  FolderAdd,
  FolderChecked,
  FolderOpened,
  Grid,
  Histogram,
  HomeFilled,
  Key,
  Link,
  Location,
  Lock,
  Menu,
  Monitor,
  OfficeBuilding,
  Operation,
  Plus,
  QuestionFilled,
  Refresh,
  RefreshRight,
  Search,
  Setting,
  SetUp,
  Share,
  Ship,
  Shop,
  Tickets,
  TrendCharts,
  Upload,
  User,
  UserFilled,
  VideoPlay,
  Warning
} from '@element-plus/icons-vue'
// Element Plus 按需引入：组件模板由 unplugin 自动导入，这里只补程序式调用的样式
import 'element-plus/es/components/message/style/css'
import 'element-plus/es/components/message-box/style/css'
import 'element-plus/es/components/loading/style/css'
import 'element-plus/es/components/notification/style/css'
import 'nprogress/nprogress.css'

import App from './App.vue'
import router from './router'
import { setupPermission } from './utils/permission'
import './styles/index.scss'

const app = createApp(App)

// 只注册用到的图标（全量注册会把几百个 SVG 都打进主包）
const iconMap = {
  ArrowDown,
  ArrowRight,
  Avatar,
  Bell,
  BellFilled,
  Box,
  CircleCheck,
  CircleClose,
  Collection,
  Connection,
  Cpu,
  DataBoard,
  DataLine,
  Delete,
  Document,
  Download,
  Expand,
  Files,
  Fold,
  FolderAdd,
  FolderChecked,
  FolderOpened,
  Grid,
  Histogram,
  HomeFilled,
  Key,
  Link,
  Location,
  Lock,
  Menu,
  Monitor,
  OfficeBuilding,
  Operation,
  Plus,
  QuestionFilled,
  Refresh,
  RefreshRight,
  Search,
  Setting,
  SetUp,
  Share,
  Ship,
  Shop,
  Tickets,
  TrendCharts,
  Upload,
  User,
  UserFilled,
  VideoPlay,
  Warning
}
for (const [key, component] of Object.entries(iconMap)) {
  app.component(key, component)
}

app.use(createPinia())
app.use(router)
setupPermission(app)

app.mount('#app')
