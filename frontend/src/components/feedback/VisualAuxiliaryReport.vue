<script setup lang="ts">
import { onBeforeUnmount, ref } from 'vue'
import type { Report } from '../../api/contracts/evaluation'
defineProps<{ observations: Report['visual_auxiliary'] }>()
const video = ref<HTMLVideoElement | null>(null), url = ref('')
const names: Record<string, string> = { neutral: '中性', happy: '高兴', sad: '悲伤', angry: '愤怒', fear: '恐惧', disgust: '厌恶', surprise: '惊讶' }
function distribution(scores: Record<string, number>) {
  return Object.entries(scores).map(([key, value]) => `${names[key] || key} ${Math.round(value * 100)}%`).join('；') || '无有效样本'
}
function load(event: Event) {
  if (url.value) URL.revokeObjectURL(url.value)
  const file = (event.target as HTMLInputElement).files?.[0]
  url.value = file ? URL.createObjectURL(file) : ''
}
function seek(seconds: number) { if (video.value) video.value.currentTime = seconds }
onBeforeUnmount(() => { if (url.value) URL.revokeObjectURL(url.value) })
</script>
<template>
  <details v-if="observations.length" style="padding: 16px; border: 1px solid #d5e3d7; border-radius: 10px; margin: 16px 0">
    <summary>视频表情辅助线索（不单独计分）</summary>
    <p>以下为抽样表情分类结果，不代表真实情绪或共情结论。原视频不保存在报告中，可选择同一原视频在本地回看片段。</p>
    <input aria-label="选择原视频以回看片段" type="file" accept="video/*" @change="load" />
    <video v-if="url" ref="video" :src="url" controls style="display: block; max-width: 100%; max-height: 280px" />
    <article v-for="(item, index) in observations" :key="index">
      <h4>{{ item.role === 'doctor' ? '医生' : '患者' }} · {{ item.valid_samples }} 个有效样本</h4>
      <p>{{ item.alignment === 'user_verified_ranges' ? '已关联用户核对的话轮时间；具体回应仍以文字为依据。' : '未对齐话轮，仅作视频概览。' }}</p>
      <p>开始窗口：{{ distribution(item.start_distribution) }}</p><p>结束窗口：{{ distribution(item.end_distribution) }}</p>
      <ul><li v-for="(span, si) in item.segments" :key="si"><button type="button" :disabled="!url" @click="seek(span.start_seconds)">{{ span.start_seconds }}–{{ span.end_seconds }} 秒</button> {{ names[span.emotion] || span.emotion }}（{{ span.sample_count }} 个样本）</li></ul>
      <p v-if="item.discrepancy_note">用户保留的差异 / 核对说明：{{ item.discrepancy_note }}</p>
    </article>
  </details>
</template>
