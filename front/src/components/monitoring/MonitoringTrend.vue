<script setup lang="ts">
import { computed } from "vue";
import { useI18n } from "vue-i18n";
import {
  isolatedTrendSamples,
  normalizeTrendSamples,
  plotFraction,
  trendExtent,
  trendPath,
  type TrendPoint,
} from "@/utils/opcuaTrendPlot";

const props = defineProps<{ samples: TrendPoint[] }>();
const { t } = useI18n();
const drawing = computed(() => {
  const samples = normalizeTrendSamples(props.samples);
  const range = trendExtent(samples);
  if (!range) return null;
  const x = (time: number) => 3 + plotFraction(time, range.time) * 144;
  const y = (value: number) => 47 - plotFraction(value, range.value) * 42;
  return {
    path: trendPath(samples, x, y),
    dots: isolatedTrendSamples(samples).map((sample) => ({
      x: x(sample.time),
      y: y(sample.value),
      time: sample.time,
    })),
  };
});
</script>

<template>
  <svg
    v-if="drawing"
    class="monitor-trend"
    viewBox="0 0 150 52"
    role="img"
    :aria-label="t('monitoring.trendWindow')"
  >
    <path class="monitor-trend__grid" d="M0 24H150 M0 48H150" />
    <path class="monitor-trend__line" :d="drawing.path" />
    <circle
      v-for="dot in drawing.dots"
      :key="dot.time"
      :cx="dot.x"
      :cy="dot.y"
      r="2.6"
      fill="currentColor"
    />
  </svg>
  <span v-else class="monitor-trend__empty">{{
    t("monitoring.trendWaiting")
  }}</span>
</template>

<style scoped>
.monitor-trend {
  display: block;
  width: min(43%, 150px);
  flex: none;
  overflow: visible;
}
.monitor-trend__grid {
  stroke: var(--border-color);
  fill: none;
  stroke-width: 1;
}
.monitor-trend__line {
  stroke: currentColor;
  fill: none;
  stroke-width: 2;
  stroke-linecap: round;
  stroke-linejoin: round;
}
.monitor-trend__empty {
  color: var(--text-secondary);
  font-size: 12px;
  text-align: right;
}
</style>
