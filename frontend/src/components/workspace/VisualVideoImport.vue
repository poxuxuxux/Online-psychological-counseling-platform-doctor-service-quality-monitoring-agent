<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { z } from 'zod'
import { request } from '../../api/client/http'
const props = defineProps<{ file: File | null; disabled?: boolean }>()
const emit = defineEmits<{ changed: [observations: Record<string, unknown>[]] }>()
const url = ref(''), busy = ref(false), notice = ref(''), confirmed = ref(false)
const role = ref<'patient' | 'doctor'>('patient'), region = ref('full'), note = ref('')
const observations = ref<Record<string, unknown>[]>([])
const schema = z.object({ status: z.enum(['available', 'unavailable']), reason: z.string(),
  samples: z.array(z.object({ seconds: z.number(), emotion: z.string(), distribution: z.record(z.string(), z.number()) })),
  duration_seconds: z.number().optional(), sampled_frames: z.number().optional(), skipped_frames: z.number().optional(),
}).passthrough()
const labels: Record<string, string> = { disabled: '后端尚未启用视觉模块，文字评价可照常进行。',
  dependencies_missing: '独立环境尚未安装视觉依赖，文字评价可照常进行。', timeout: '视觉分析超时，可继续文字评价。',
  busy: '已有视频正在分析，请稍后重试。', no_usable_faces: '没有可靠的单人面部样本，可继续文字评价。',
  invalid_video: '视频无效或超过5分钟，可继续文字评价。' }
watch(() => props.file, file => {
  if (url.value) URL.revokeObjectURL(url.value)
  url.value = file && typeof URL.createObjectURL === 'function' ? URL.createObjectURL(file) : ''
  observations.value = []; confirmed.value = false; notice.value = ''; emit('changed', [])
}, { immediate: true })
onBeforeUnmount(() => { if (url.value) URL.revokeObjectURL(url.value) })
async function analyze() {
  if (!props.file || !confirmed.value || busy.value) return
  const file = props.file
  busy.value = true; notice.value = ''
  try {
    const suffix = file.name.slice(file.name.lastIndexOf('.')).toLowerCase()
    const result = await request('/api/v1/media/visual?format=' + encodeURIComponent(suffix) + '&region=' + region.value,
      schema, { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file }, 190_000)
    if (file !== props.file) return
    if (result.status !== 'available') { notice.value = labels[result.reason] || '视觉分析不可用，可继续文字评价。'; return }
    observations.value = [...observations.value.filter(row => row.role !== role.value),
      { ...result, role: role.value, role_confirmed: true, discrepancy_note: note.value.trim().slice(0, 500) }]
    emit('changed', observations.value)
    notice.value = `已记录${role.value === 'patient' ? '患者' : '医生'}的 ${result.samples.length} 个有效样本；跳过 ${result.skipped_frames || 0} 帧。可换另一个角色继续分析。`
  } catch { notice.value = '视觉分析未完成，转写与文字评价不受影响。' }
  finally { busy.value = false }
}
function clear() { observations.value = []; emit('changed', []); notice.value = '已移除视觉线索。' }
</script>
<template>
  <details v-if="url" class="visual-import">
    <summary>可选：面部表情辅助分析（DeepFace）</summary>
    <p>本地预览原视频。仅分析指定区域中的单张人脸，多人、遮挡或检测失败的帧会跳过。表情分类不代表真实心理状态，评分仍以对话文本为依据。</p>
    <video :src="url" controls preload="metadata" style="max-width: 100%; max-height: 280px" />
    <div class="visual-controls">
      <label>人物 <select v-model="role" :disabled="busy" @change="confirmed = false"><option value="patient">患者</option><option value="doctor">医生</option></select></label>
      <label>所在区域 <select v-model="region" :disabled="busy" @change="confirmed = false"><option value="full">整个画面（单人）</option><option value="left">画面左半边</option><option value="right">画面右半边</option></select></label>
    </div>
    <p>请确认所选区域在整段视频中始终对应此人。镜头切换导致人物改变时，请先拆分视频；本版不自动跟踪身份。</p>
    <label><input v-model="confirmed" type="checkbox" :disabled="busy" />我已核对画面区域与人物角色</label>
    <p><label>与文字不一致或需核对之处（可选，分析时保存）<textarea v-model="note" maxlength="500" :disabled="busy" placeholder="例如：38–45秒表情分类与患者陈述不一致，需回看原片段。" /></label></p>
    <button type="button" class="button secondary" :disabled="!confirmed || busy || disabled" @click="analyze">{{ busy ? '视觉分析中，可继续核对文字…' : '分析此人物的表情' }}</button>
    <button v-if="observations.length" type="button" class="text-button" :disabled="busy" @click="clear">移除全部视觉线索</button>
    <p role="status">{{ notice }}</p>
    <p v-if="observations.length">已保存：{{ observations.map(row => row.role === 'patient' ? '患者' : '医生').join('、') }}。核对话轮起止秒数后可关联对话；未填写时仅作视频概览。</p>
  </details>
</template>
<style scoped>
.visual-import { margin: 14px 0; padding: 12px; border: 1px solid #d5e3d7; border-radius: 8px; }
.visual-import p { font-size: 13px; line-height: 1.8; }
.visual-controls { display: flex; flex-wrap: wrap; gap: 16px; margin: 12px 0; }
textarea { display: block; width: 100%; box-sizing: border-box; min-height: 65px; }
</style>
