<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { z } from 'zod'
import { request } from '../../api/client/http'
import { SessionSchema, type Session } from '../../api/contracts/evaluation'
import Icon from '../base/Icon.vue'
import VisualVideoImport from './VisualVideoImport.vue'

const props = defineProps<{ disabled?: boolean; offline?: boolean }>()
const emit = defineEmits<{ imported: [session: Session] }>()
const file = ref<File | null>(null)
const input = ref<HTMLInputElement | null>(null)
const dragging = ref(false)
const duration = ref<number | null>(null)
const previewUrl = ref('')
const editingManually = ref(false)
const accept = '.wav,.mp3,.m4a,.mp4,.mov,.mkv,.webm,.ogg,.opus,.flac,.aac,.avi'
const busy = ref(false), error = ref(''), confirmed = ref(false)
const result = ref<{ text: string; duration_seconds: number; model: string; source_modality: 'audio' | 'video' } | null>(null)
const visualObservations = ref<Record<string, unknown>[]>([])
const turns = ref<{ id: string; role: 'unknown' | 'doctor' | 'patient'; content: string; start?: string; end?: string }[]>([])
const canImport = computed(() => confirmed.value && turns.value.length > 0
  && turns.value.every(turn => turn.role !== 'unknown' && turn.content.trim()))
const transcriptSchema = z.object({
  text: z.string(), duration_seconds: z.number(), model: z.string(),
  source_modality: z.enum(['audio', 'video']),
})
const fileMeta = computed(() => {
  if (!file.value) return ''
  const size = file.value.size >= 1024 * 1024
    ? `${(file.value.size / (1024 * 1024)).toFixed(1)} MiB`
    : `${Math.ceil(file.value.size / 1024)} KiB`
  const seconds = result.value?.duration_seconds ?? duration.value
  if (seconds === null) return size
  const wholeSeconds = Math.floor(seconds)
  const time = [Math.floor(wholeSeconds / 60), wholeSeconds % 60]
    .map((part) => String(part).padStart(2, '0')).join(':')
  return `${time} · ${size}`
})
const suffixOf = (selected: File) => selected.name.match(/\.[^.]+$/)?.[0].toLowerCase() ?? ''
const isVideo = computed(() => !!file.value && (
  file.value.type.startsWith('video/') || ['.mp4', '.mov', '.mkv', '.webm', '.avi'].includes(suffixOf(file.value))
))
watch(file, (selected, _, onCleanup) => {
  duration.value = null
  previewUrl.value = ''
  if (!selected || typeof URL.createObjectURL !== 'function') return
  const media = document.createElement('video')
  const url = URL.createObjectURL(selected)
  if (props.offline) previewUrl.value = url
  media.preload = 'metadata'
  media.onloadedmetadata = () => {
    if (file.value === selected && Number.isFinite(media.duration)) duration.value = media.duration
  }
  media.src = url
  onCleanup(() => {
    media.onloadedmetadata = null
    media.removeAttribute('src')
    URL.revokeObjectURL(url)
  })
})
function setFile(selected: File | null) {
  if (props.disabled || busy.value) return
  file.value = null
  visualObservations.value = []
  result.value = null
  turns.value = []
  confirmed.value = false
  editingManually.value = false
  error.value = ''
  if (!selected) return
  if (!accept.split(',').includes(suffixOf(selected))) {
    error.value = '请选择受支持的音频或视频文件。'
  } else if (selected.size > 64 * 1024 * 1024) {
    error.value = '单个文件最多 64 MiB，请拆分后上传。'
  } else {
    file.value = selected
  }
}
function selectFile(event: Event) {
  const target = event.target as HTMLInputElement
  setFile(target.files?.[0] ?? null)
  target.value = ''
}
function dropFile(event: DragEvent) {
  dragging.value = false
  const files = event.dataTransfer?.files
  if (!files?.length || props.disabled || busy.value) return
  if (files.length > 1) {
    error.value = '每次请选择一个音频或视频文件。'
    return
  }
  setFile(files[0] ?? null)
}
async function transcribe() {
  const selected = file.value
  if (!selected || busy.value || props.disabled) return
  if (props.offline) {
    if (!editingManually.value) {
      editingManually.value = true
      addTurn()
    }
    return
  }
  error.value = ''
  busy.value = true
  result.value = null
  turns.value = []
  confirmed.value = false
  try {
    result.value = await request('/api/v1/media/transcribe?format=' + encodeURIComponent(suffixOf(selected)), transcriptSchema, {
      method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: selected,
    }, 240_000)
    turns.value = [{ id: crypto.randomUUID(), role: 'unknown', content: result.value.text }]
  } catch (exc) { error.value = (exc as Error).message }
  finally { busy.value = false }
}
function addTurn() {
  confirmed.value = false
  turns.value.push({ id: crypto.randomUUID(), role: 'unknown', content: '' })
}
function splitLines() {
  turns.value = turns.value.flatMap(turn => turn.content.split(/\n+/).filter(text => text.trim()).map(content => ({
    id: crypto.randomUUID(), role: turn.role, content: content.trim(),
  })))
  confirmed.value = false
}
function importTranscript() {
  if (props.disabled || !canImport.value || (!result.value && !editingManually.value)) return
  const mediaDuration = result.value?.duration_seconds ?? duration.value
  const observations = props.offline ? [] : visualObservations.value
  const ranges = observations.length && mediaDuration !== null ? turns.value.flatMap((turn, index) => {
    const start = Number(turn.start), end = Number(turn.end)
    if (!turn.start?.trim() || !turn.end?.trim() || !Number.isFinite(start) || !Number.isFinite(end)
        || start < 0 || start >= end || end > mediaDuration)
      return []
    return [{ message_id: 'media-m' + index, start_seconds: start, end_seconds: end, verified_by_user: true }]
  }) : []
  const session = SessionSchema.parse({
    session_id: 'media-' + crypto.randomUUID(),
    source_id: props.offline ? 'user-entered-transcript' : 'user-confirmed-asr',
    history_complete: false, observation_complete: false, consultation_round: 'unknown',
    service_context: {
      transcript_source: result.value?.source_modality ?? (isVideo.value ? 'video' : 'audio'),
      transcription_model: result.value?.model,
      transcript_verified_by_user: true, speaker_roles_verified_by_user: true,
      media_duration_seconds: mediaDuration,
      timestamps_available: false,
      visual_analysis: observations.length > 0,
      ...(observations.length ? { visual_observations: observations, dialogue_time_ranges: ranges } : {}),
    },
    messages: turns.value.map((turn, index) => ({
      message_id: 'media-m' + index, sequence: index, role: turn.role,
      content: turn.content.trim(), modality: 'text', message_kind: 'dialogue', timestamp: null,
    })),
  })
  emit('imported', session)
  confirmed.value = false
  error.value = '转写会话已导入列表，可查看内容后点击评价。'
}
</script>

<template>
  <div class="media-import">
    <div :class="['media-drop-zone', { dragging }]" @dragover.prevent="dragging = !disabled && !busy"
      @dragleave.self="dragging = false" @drop.prevent="dropFile">
      <div class="media-illustration" aria-hidden="true">
        <span class="media-document"><Icon name="play" :size="22" /><Icon name="waveform" :size="24" /></span>
      </div>
      <div class="media-drop-copy">
        <h3>{{ offline ? '选择音频或视频文件' : '上传音频或视频文件' }}</h3>
        <p>拖拽文件到此处，或 <button class="media-file-button" type="button" :disabled="disabled || busy" @click="input?.click()">点击选择文件</button></p>
        <p class="media-file-limits">支持 MP3 / WAV / M4A / MP4 等，单文件最大 64 MiB{{ offline ? '' : '，最长 5 分钟' }}</p>
      </div>
      <input ref="input" aria-label="选择语音或视频文件" type="file" hidden :accept="accept"
        :disabled="disabled || busy" @change="selectFile" />
    </div>
    <div v-if="file" class="media-file-row">
      <span class="media-file-icon"><Icon name="play" :size="17" /></span>
      <div class="media-file-info">
        <strong :title="file.name">{{ file.name }}</strong>
        <span>{{ fileMeta }}</span>
      </div>
      <button class="media-remove" type="button" aria-label="移除文件" :disabled="disabled || busy" @click="setFile(null)"><Icon name="close" :size="15" /></button>
      <div class="media-submit">
        <button class="button primary" type="button" :disabled="busy || disabled" aria-describedby="transcription-notice" @click="transcribe">
          <Icon name="waveform" :size="17" />{{ offline ? '录入转写稿' : busy ? '转写中…' : '开始转写' }}
        </button>
      </div>
    </div>
    <p v-if="file" id="transcription-notice" class="media-notice">
      {{ offline ? '文件保留在浏览器中。可边听边录入文字，或粘贴已有的转写稿。' : '开始转写后，音轨将发送至阿里云百炼，可能产生调用费用。' }}
    </p>
    <template v-if="offline && editingManually && previewUrl">
      <video v-if="isVideo" class="media-player media-video" :src="previewUrl" controls preload="metadata" playsinline />
      <audio v-else class="media-player" :src="previewUrl" controls preload="metadata" />
    </template>
    <VisualVideoImport v-if="!offline && file && isVideo" :file="file" :disabled="disabled || busy"
      @changed="visualObservations = $event; confirmed = false" />
    <p v-if="error" role="status">{{ error }}</p>
    <template v-if="result || editingManually">
      <p v-if="result">音轨 {{ Math.round(result.duration_seconds) }} 秒。请核对转写文字，并按讲话顺序拆分医生 / 患者话轮。本接口不自动标注角色或逐句时间。</p>
      <p v-else>请按讲话顺序填写每段文字，并选择医生或患者。</p>
      <div v-for="(turn, index) in turns" :key="turn.id" class="media-turn">
        <label>第 {{ index + 1 }} 段角色
          <select v-model="turn.role" :disabled="disabled" @change="confirmed = false">
            <option value="unknown">请选择角色</option><option value="doctor">医生</option><option value="patient">患者</option>
          </select>
        </label>
        <textarea v-model="turn.content" :aria-label="'第' + (index + 1) + '段转写文字'" :disabled="disabled"
          rows="4" @input="confirmed = false"></textarea>
        <div v-if="visualObservations.length" class="media-actions">
          <label>视频起始秒 <input v-model="turn.start" inputmode="decimal" size="6" :disabled="disabled" @input="confirmed = false" /></label>
          <label>结束秒 <input v-model="turn.end" inputmode="decimal" size="6" :disabled="disabled" @input="confirmed = false" /></label>
          <small>可填写已核对的时间用于对齐话轮，留空则仅展示视频概览。</small>
        </div>
        <button type="button" class="text-button" :disabled="disabled" @click="turns.splice(index, 1); confirmed = false">删除这段</button>
      </div>
      <div class="media-actions">
        <button class="button secondary" type="button" :disabled="disabled" @click="addTurn">新增一段</button>
        <button class="button secondary" type="button" :disabled="disabled" @click="splitLines">按换行拆成多段</button>
      </div>
      <label class="media-confirm"><input v-model="confirmed" type="checkbox" :disabled="disabled" />我已核对文字和每段角色，确认可用于本次评价</label>
      <button class="button primary" type="button" :disabled="!canImport || disabled" @click="importTranscript">确认并导入会话</button>
    </template>
  </div>
</template>

<style scoped>
.media-import { color: #253e31; }
.media-import p { font-size: 13px; line-height: 1.65; }
.media-drop-zone {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 25px;
  min-height: 108px;
  padding: 14px 18px;
  border: 1px dashed #a7cbb5;
  border-radius: 9px;
  background: #f2f9f4;
}
.media-drop-zone.dragging { border-color: #338758; background: #e2f4e8; }
.media-illustration { display: grid; flex: 0 0 124px; place-items: center; min-height: 67px; background: radial-gradient(ellipse at 50% 94%, #cce9d7 0%, transparent 68%); }
.media-document { display: grid; width: 59px; height: 62px; align-content: center; justify-items: center; border: 1px solid #93c8a7; border-radius: 8px; background: linear-gradient(140deg, #f8fdf9, #d4eddb); color: #22804a; box-shadow: 0 5px 16px -9px #398359; }
.media-drop-copy { padding-left: 24px; border-left: 1px solid #c7dfcf; }
.media-drop-copy h3 { margin: 0 0 3px; font-size: 16px; color: #172d21; }
.media-drop-copy p { margin: 0; }
.media-file-limits, .media-notice { color: #496055; }
.media-file-button { border: 0; padding: 0; background: transparent; color: #176539; font: inherit; font-weight: 650; text-decoration: underline; cursor: pointer; }
.media-file-button:disabled { opacity: .55; cursor: default; }
.media-file-row { display: flex; align-items: center; gap: 12px; margin-top: 9px; padding: 5px 8px 5px 12px; border-radius: 8px; background: #eef6f0; }
.media-file-icon { display: grid; flex: 0 0 27px; height: 27px; place-items: center; border-radius: 5px; background: #32875b; color: white; }
.media-file-info { display: grid; flex: 1; min-width: 0; font-size: 13px; }
.media-file-info strong { overflow: hidden; color: #1d3328; text-overflow: ellipsis; white-space: nowrap; }
.media-file-info span { color: #496055; font-size: 12px; font-variant-numeric: tabular-nums; }
.media-remove { display: grid; flex: 0 0 30px; height: 30px; place-items: center; border: 1px solid #cadfd1; border-radius: 50%; background: #f8fcf9; color: #365246; cursor: pointer; }
.media-remove:hover:not(:disabled) { background: #e4f0e8; }
.media-remove:disabled { opacity: .55; cursor: default; }
.media-submit { padding-left: 12px; border-left: 1px solid #cbe0d2; }
.media-submit .button { min-height: 34px; gap: 7px; padding: 6px 14px; white-space: nowrap; }
.media-import .media-notice { margin: 5px 0 0; font-size: 12px; }
.media-player { display: block; width: min(100%, 440px); margin-top: 12px; }
.media-video { max-height: 250px; border-radius: 8px; background: #15251e; }
@media (max-width: 600px) {
  .media-drop-zone { justify-content: flex-start; gap: 12px; padding: 12px; }
  .media-illustration { flex-basis: 44px; }
  .media-document { width: 42px; height: 48px; }
  .media-drop-copy { padding-left: 12px; }
  .media-file-row { flex-wrap: wrap; gap: 8px; }
  .media-submit { display: flex; flex-basis: 100%; padding-left: 0; border-left: 0; }
  .media-submit .button { min-height: 44px; }
}
.media-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin: 12px 0; }
.media-turn { margin: 16px 0; padding: 12px; border: 1px solid #dfe8dd; border-radius: 8px; }
.media-turn label { display: flex; gap: 10px; align-items: center; font-size: 13px; }
.media-turn select { padding: 5px; border: 1px solid #cbdcd0; border-radius: 5px; }
.media-turn textarea { display: block; width: 100%; box-sizing: border-box; margin: 10px 0; padding: 10px; border: 1px solid #cbdcd0; border-radius: 6px; font: inherit; font-size: 13px; line-height: 1.7; }
.media-confirm { display: flex; align-items: center; gap: 8px; margin: 14px 0; font-size: 13px; }
</style>
