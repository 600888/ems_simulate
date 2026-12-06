<template>
  <div class="point-import-progress" role="status" aria-live="polite">
    <el-progress :percentage="task.progress" :status="progressStatus" />
    <p v-if="task.status !== 'failed'">
      {{ t(`pointImport.${task.stage}`) }}
      <template v-if="task.rows_total">
        ·
        {{
          t("pointImport.rows", {
            completed: task.rows_completed,
            total: task.rows_total,
          })
        }}
      </template>
    </p>
    <p v-else>{{ task.error || t("pointImport.failed") }}</p>
  </div>
</template>

<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import type { PointImportProgress } from "@/api/pointImportApi";

const props = defineProps<{ task: PointImportProgress }>();
const { t } = useI18n();
const progressStatus = computed(() => {
  if (props.task.status === "completed") return "success";
  if (props.task.status === "failed") return "exception";
  return undefined;
});
</script>

<style scoped>
.point-import-progress {
  margin: 12px 0;
}
.point-import-progress p {
  margin: 6px 0 0;
  color: var(--el-text-color-secondary);
  overflow-wrap: anywhere;
}
</style>
