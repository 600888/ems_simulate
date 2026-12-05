<script setup lang="ts">
import { computed, ref } from "vue";
import { useI18n } from "vue-i18n";
import { formatBeijingDateTime, formatBeijingTime } from "@/utils/beijingTime";
import {
  isolatedTrendSamples,
  nearestTrendSample,
  normalizeTrendSamples,
  plotFraction,
  plotValue,
  trendExtent,
  trendPath,
  type TrendPoint,
} from "@/utils/opcuaTrendPlot";

const props = defineProps<{ samples: TrendPoint[]; unit?: string | null }>();
const { t } = useI18n();
const plot = {
  width: 320,
  height: 64,
  left: 5,
  right: 315,
  top: 6,
  bottom: 58,
};
const plotWidth = plot.right - plot.left;
const plotHeight = plot.bottom - plot.top;
const pointerX = ref<number | null>(null);
const samples = computed(() => normalizeTrendSamples(props.samples));

function formatValueTick(value: number) {
  const magnitude = Math.abs(value);
  return magnitude >= 100000 || (magnitude > 0 && magnitude < 0.001)
    ? value.toExponential(2)
    : Number(value.toPrecision(6)).toString();
}

const drawing = computed(() => {
  const range = trendExtent(samples.value);
  if (!range) return null;
  const x = (time: number) =>
    plot.left + plotFraction(time, range.time) * plotWidth;
  const y = (value: number) =>
    plot.bottom - plotFraction(value, range.value) * plotHeight;
  const firstTime = samples.value[0].time;
  const lastTime = samples.value[samples.value.length - 1].time;
  return {
    range,
    x,
    y,
    valueTicks: [1, 0.5, 0].map((fraction) =>
      formatValueTick(plotValue(fraction, range.value)),
    ),
    timeTicks: (firstTime === lastTime
      ? [firstTime]
      : [firstTime, lastTime]
    ).map((time) => ({ time, label: formatBeijingTime(time) })),
    path: trendPath(samples.value, x, y),
    dots: isolatedTrendSamples(samples.value).map((sample) => ({
      x: x(sample.time),
      y: y(sample.value),
      time: sample.time,
    })),
  };
});

const hovered = computed(() => {
  const graph = drawing.value;
  if (!graph || pointerX.value === null) return null;
  const fraction = (pointerX.value - plot.left) / plotWidth;
  const time = plotValue(Math.min(1, Math.max(0, fraction)), graph.range.time);
  const sample = nearestTrendSample(samples.value, time, graph.range.time);
  if (!sample) return null;
  return { sample, x: graph.x(sample.time), y: graph.y(sample.value) };
});

function trackPointer(event: PointerEvent) {
  const svg = event.currentTarget as SVGElement;
  const { left, width } = svg.getBoundingClientRect();
  pointerX.value =
    width > 0 ? ((event.clientX - left) / width) * plot.width : null;
}
</script>

<template>
  <div v-if="drawing" class="monitor-trend">
    <div class="monitor-trend__value-axis" aria-hidden="true">
      <span
        v-for="(label, index) in drawing.valueTicks"
        :key="index"
        :title="label"
        >{{ label }}</span
      >
    </div>
    <svg
      class="monitor-trend__plot"
      :viewBox="`0 0 ${plot.width} ${plot.height}`"
      preserveAspectRatio="none"
      role="img"
      :aria-label="t('monitoring.trendWindow')"
      @pointerenter="trackPointer"
      @pointermove="trackPointer"
      @pointerleave="pointerX = null"
      @pointercancel="pointerX = null"
    >
      <rect :width="plot.width" :height="plot.height" fill="transparent" />
      <path
        class="monitor-trend__axis"
        :d="`M${plot.left} ${plot.top}V${plot.bottom}H${plot.right}`"
      />
      <path class="monitor-trend__line" :d="drawing.path" />
      <circle
        v-for="dot in drawing.dots"
        :key="dot.time"
        :cx="dot.x"
        :cy="dot.y"
        r="2.4"
        fill="currentColor"
      />
      <g v-if="hovered" class="monitor-trend__cursor">
        <line
          :x1="hovered.x"
          :x2="hovered.x"
          :y1="plot.top"
          :y2="plot.bottom"
        />
        <circle :cx="hovered.x" :cy="hovered.y" r="3.5" />
      </g>
    </svg>
    <div class="monitor-trend__time-axis" aria-hidden="true">
      <div
        class="monitor-trend__time-ticks"
        :class="{ 'is-single': drawing.timeTicks.length === 1 }"
      >
        <time
          v-for="tick in drawing.timeTicks"
          :key="tick.time"
          :datetime="new Date(tick.time).toISOString()"
          :title="formatBeijingDateTime(tick.time, false)"
          >{{ tick.label }}</time
        >
      </div>
    </div>
    <div v-if="hovered" class="monitor-trend__tooltip" role="tooltip">
      <time :datetime="hovered.sample.timestamp ?? undefined">{{
        formatBeijingDateTime(hovered.sample.time, false)
      }}</time>
      <strong>{{ hovered.sample.value }}{{ unit ? ` ${unit}` : "" }}</strong>
    </div>
  </div>
  <span v-else class="monitor-trend__empty">{{
    t("monitoring.trendWaiting")
  }}</span>
</template>

<style scoped>
.monitor-trend {
  position: relative;
  display: grid;
  grid-template-columns: minmax(0, max-content) minmax(0, 1fr);
  column-gap: 4px;
  min-width: 0;
}
.monitor-trend__value-axis,
.monitor-trend__time-axis {
  color: var(--text-secondary);
  font-size: 11px;
  line-height: 12px;
  font-variant-numeric: tabular-nums;
}
.monitor-trend__value-axis {
  display: grid;
  grid-template-rows: 12px 1fr 12px;
  align-items: center;
  justify-items: end;
  max-width: 8ch;
}
.monitor-trend__value-axis span {
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.monitor-trend__time-axis {
  grid-column: 2;
  container: monitor-trend-time / inline-size;
}
.monitor-trend__time-ticks {
  display: flex;
  justify-content: space-between;
  gap: 4px;
  white-space: nowrap;
}
.monitor-trend__time-ticks.is-single {
  justify-content: center;
}
@container monitor-trend-time (max-width: 96px) {
  .monitor-trend__time-ticks:not(.is-single) {
    justify-content: flex-end;
  }
  .monitor-trend__time-ticks:not(.is-single) time:first-child {
    display: none;
  }
}
.monitor-trend__plot {
  display: block;
  width: 100%;
  height: 64px;
  cursor: crosshair;
}
.monitor-trend__axis {
  fill: none;
  stroke: var(--text-secondary);
  stroke-opacity: 0.55;
  stroke-width: 1;
  vector-effect: non-scaling-stroke;
}
.monitor-trend__line {
  stroke: currentColor;
  fill: none;
  stroke-width: 2;
  stroke-linecap: round;
  stroke-linejoin: round;
  vector-effect: non-scaling-stroke;
}
.monitor-trend__cursor {
  pointer-events: none;
}
.monitor-trend__cursor line,
.monitor-trend__cursor circle {
  stroke: currentColor;
  vector-effect: non-scaling-stroke;
}
.monitor-trend__cursor line {
  stroke-dasharray: 3 3;
}
.monitor-trend__cursor circle {
  fill: var(--panel-bg);
  stroke-width: 2;
}
.monitor-trend__tooltip {
  position: absolute;
  right: 0;
  bottom: calc(100% + 4px);
  z-index: 2;
  display: grid;
  gap: 3px;
  width: max-content;
  max-width: min(200px, calc(100% + 64px));
  padding: 6px 9px;
  border: 1px solid var(--border-color);
  border-radius: 6px;
  background: var(--panel-bg);
  box-shadow: var(--box-shadow-base);
  color: var(--text-primary);
  pointer-events: none;
  overflow-wrap: anywhere;
  font-size: 12px;
  line-height: 1.4;
  font-variant-numeric: tabular-nums;
}
.monitor-trend__tooltip time {
  color: var(--text-secondary);
}
.monitor-trend__empty {
  display: flex;
  align-items: center;
  min-height: 64px;
  color: var(--text-secondary);
  font-size: 12px;
}
</style>
