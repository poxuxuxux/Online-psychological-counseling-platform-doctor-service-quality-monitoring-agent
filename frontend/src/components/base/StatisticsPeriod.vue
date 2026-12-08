<script setup lang="ts">
import { computed } from 'vue'
import type { DateRange } from '../../composables/dateRange'

const props = defineProps<{
  period: { period_start: string; period_end: string }
  requested: DateRange
}>()

const differs = computed(() =>
  props.period.period_start !== props.requested.start || props.period.period_end !== props.requested.end,
)
</script>

<template>
  <div class="statistics-period" role="status">
    <p>统计区间 <strong>{{ period.period_start }} 至 {{ period.period_end }}</strong></p>
    <p v-if="differs" class="statistics-period-note">
      选定区间为 {{ requested.start }} 至 {{ requested.end }}，当前数据按上方实际区间展示。
    </p>
  </div>
</template>

<style scoped>
.statistics-period {
  color: #456052;
  font-size: 14px;
  line-height: 1.6;
}
.statistics-period p {
  margin: 0;
}
.statistics-period strong {
  color: #243f30;
  font-variant-numeric: tabular-nums;
}
.statistics-period .statistics-period-note {
  margin-top: 4px;
  color: #79501f;
}
</style>
