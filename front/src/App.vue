<script setup lang="ts">
import Sidebar from "./views/SideBar.vue";
import AppHeader from "@/components/header/AppHeader.vue";
import TagsView from "@/components/layout/TagsView.vue";
import SettingsView from "@/views/SettingsView.vue";
import LogViewerDialog from "@/components/logs/LogViewerDialog.vue";
import { currentTheme } from "@/utils/theme";
import {
  sidebarOverlayMode,
  closeSidebarOverlay,
} from "@/components/header/isCollapse";
import { isTauri, onCloseRequested } from "@/utils/tauri";
import {
  computed,
  ref,
  watch,
  onMounted,
  onUnmounted,
  defineAsyncComponent,
} from "vue";
import { useI18n } from "vue-i18n";
import { useRoute, useRouter } from "vue-router";
import {
  currentLocale,
  setLocale,
  initializeDisplaySettings,
} from "@/composables/useAppSettings";
import { visitedViews } from "@/store/tagsView";
import { getLogErrorCount, resetLogErrorCount } from "@/api/logApi";
import { deviceStartupBlocked } from "@/composables/backendStartup";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import en from "element-plus/es/locale/lang/en";

const isClosing = ref(false);
const DeviceManagementDialog = defineAsyncComponent(
  () => import("@/components/device/DeviceManagementDialog.vue"),
);
const deviceManagementVisible = ref(false);
const deviceManagementMounted = ref(false);
function openDeviceManagement() {
  deviceManagementMounted.value = true;
  deviceManagementVisible.value = true;
}
const settingsVisible = ref(false);
const toolsVisible = ref(false);
const ToolsView = defineAsyncComponent(() => import("@/views/ToolsView.vue"));
const logVisible = ref(false);
const logErrorCount = ref(0);
let errorCountTimer: number | null = null;
let stopDisplaySettings: (() => void) | undefined;

// 应用持久化的语言设置
const { locale: i18nLocale, t } = useI18n();
i18nLocale.value = currentLocale.value;

const route = useRoute();
const router = useRouter();
const isStandaloneView = computed(() => route.meta.standalone === true);
const elementLocale = computed(() =>
  currentLocale.value === "en-US" ? en : zhCn,
);

// 监听语言切换
watch(currentLocale, (val) => {
  i18nLocale.value = val;
});

const openSettings = () => {
  settingsVisible.value = true;
};

const openLogs = () => {
  logErrorCount.value = 0;
  resetLogErrorCount();
  logVisible.value = true;
};

onMounted(async () => {
  stopDisplaySettings = initializeDisplaySettings();
  if (isStandaloneView.value) return;

  if (isTauri()) {
    await onCloseRequested(() => {
      isClosing.value = true;
    });
  }

  // 应用启动时，如果当前路由为根路径且有已保存的标签页，自动跳转到最后访问的标签页
  // 注意：需要等待 router.isReady() 确保路由已解析，避免 hash 路由下 path 暂时为 '/'
  await router.isReady();
  const currentPath = router.currentRoute.value.path;
  if (
    (currentPath === "/" || currentPath === "") &&
    visitedViews.value.length > 0
  ) {
    const lastView = visitedViews.value[visitedViews.value.length - 1];
    if (lastView.path) {
      router.push(lastView.path);
    }
  }

  // 轮询错误日志数量
  await fetchLogErrorCount();
  errorCountTimer = setInterval(fetchLogErrorCount, 1000);
});

onUnmounted(() => {
  stopDisplaySettings?.();
  if (errorCountTimer) {
    clearInterval(errorCountTimer);
    errorCountTimer = null;
  }
});

async function fetchLogErrorCount() {
  try {
    const res = await getLogErrorCount();
    logErrorCount.value = res.error_count || 0;
  } catch {
    // 静默失败
  }
}
</script>

<template>
  <el-config-provider :locale="elementLocale">
    <router-view v-if="isStandaloneView" />
    <template v-else>
      <div :class="`theme-wrapper theme-${currentTheme}`">
        <!-- 关闭动画覆盖层 -->
        <Transition name="close-fade">
          <div v-if="isClosing" class="closing-overlay">
            <div class="closing-content">
              <div class="closing-spinner"></div>
              <div class="closing-text">{{ $t("app.closing") }}</div>
            </div>
          </div>
        </Transition>
        <el-container class="app-container">
          <Sidebar />
          <!-- 侧边栏 overlay 遮罩 (small 断点下展开时显示) -->
          <div
            class="sidebar-overlay"
            :class="{ active: sidebarOverlayMode }"
            @click="closeSidebarOverlay"
          ></div>
          <el-container direction="vertical">
            <AppHeader
              @open-settings="openSettings"
              @open-tools="toolsVisible = true"
              @open-logs="openLogs"
              @open-device-management="openDeviceManagement"
              :log-error-count="logErrorCount"
              :device-startup-blocked="deviceStartupBlocked"
            />
            <!-- 标签页 -->
            <TagsView />
            <el-main class="main-content">
              <el-scrollbar view-class="app-scrollbar-view">
                <div class="app-view-container">
                  <router-view
                    v-if="!deviceStartupBlocked"
                    v-slot="{ Component, route }"
                  >
                    <keep-alive>
                      <component :is="Component" :key="route.fullPath" />
                    </keep-alive>
                  </router-view>
                </div>
              </el-scrollbar>
            </el-main>
            <!-- 全局底部版权 -->
            <footer class="app-footer">Copyright © 2026 CDY</footer>
          </el-container>
        </el-container>
      </div>

      <!-- 设置弹框 -->
      <el-dialog
        v-model="settingsVisible"
        :title="$t('app.settings')"
        width="900px"
        top="4vh"
        :close-on-click-modal="true"
        class="settings-dialog"
      >
        <SettingsView v-if="!deviceStartupBlocked" />
      </el-dialog>

      <!-- 日志查看器 -->
      <el-dialog
        v-model="toolsVisible"
        :title="t('tools.title')"
        width="1000px"
        top="4vh"
        class="settings-dialog"
      >
        <ToolsView />
      </el-dialog>

      <LogViewerDialog v-model:visible="logVisible" />
      <DeviceManagementDialog
        v-if="deviceManagementMounted && !deviceStartupBlocked"
        v-model:visible="deviceManagementVisible"
      />
    </template>
  </el-config-provider>
</template>

<style lang="scss">
.theme-wrapper {
  container-type: inline-size;
  height: var(--app-viewport-height, 100vh);
  width: var(--app-viewport-width, 100vw);
  overflow: hidden;
  background-color: var(--bg-main);
  transition: background-color 0.3s ease;
}

.app-container {
  height: 100%;
  min-height: 0;
  width: 100%;
  position: relative;
}

.app-container > .el-container {
  position: relative;
  min-width: 0;
  min-height: 0;
}

.main-content {
  flex: 1;
  padding: 0 !important;
  background-color: var(--bg-main);
  overflow: hidden;
  display: flex;
  flex-direction: column;
}

/* 修复内容不足时 footer 上浮的问题 */
.app-scrollbar-view {
  height: 100%;
  min-height: 100%;
  display: flex;
  flex-direction: column;
}

.app-view-container {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.app-footer {
  position: absolute;
  right: 0;
  bottom: 0;
  left: 0;
  z-index: 2;
  height: var(--footer-height);
  line-height: var(--footer-height);
  text-align: center;
  font-size: 13px;
  color: var(--text-secondary);
  opacity: 0.6;
  background-color: transparent;
  overflow: hidden;
  pointer-events: none;
}

/* small 断点下侧边栏 overlay 遮罩 */
.sidebar-overlay {
  display: none;
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.35);
  z-index: 998;
  opacity: 0;
  transition: opacity 0.3s ease;
  pointer-events: none;

  &.active {
    display: block;
    opacity: 1;
    pointer-events: auto;
  }
}

/* 关闭动画 */
.closing-overlay {
  position: fixed;
  inset: 0;
  background: linear-gradient(135deg, #0f0c29, #302b63, #24243e);
  z-index: 9999;
  display: flex;
  align-items: center;
  justify-content: center;
}

.closing-content {
  text-align: center;
}

.closing-spinner {
  display: inline-block;
  width: 36px;
  height: 36px;
  border: 3px solid rgba(255, 255, 255, 0.15);
  border-top-color: #4fc3f7;
  border-radius: 50%;
  animation: closing-spin 0.7s linear infinite;
  margin-bottom: 16px;
}

.closing-text {
  color: #ccc;
  font-size: 14px;
  letter-spacing: 1px;
}

@keyframes closing-spin {
  to {
    transform: rotate(360deg);
  }
}

.close-fade-enter-active {
  animation: close-fade-in 0.4s ease forwards;
}

@keyframes close-fade-in {
  from {
    opacity: 0;
  }
  to {
    opacity: 1;
  }
}
</style>

<!-- 设置弹框：去除默认内边距 -->
<style lang="scss">
.settings-dialog {
  max-width: calc(var(--app-viewport-width, 100vw) - 32px);

  .el-dialog__body {
    padding: 0;
    overflow: hidden;
  }
}
</style>
