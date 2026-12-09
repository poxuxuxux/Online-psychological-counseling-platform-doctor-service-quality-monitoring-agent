<script setup lang="ts">
import { ref } from 'vue'
import type { Session } from '../../api/contracts/evaluation'
import Icon from '../base/Icon.vue'
import MediaTranscriptImport from './MediaTranscriptImport.vue'

const props = defineProps<{
  disabled?: boolean
  offline?: boolean
  uploadPhase?: 'idle' | 'uploading' | 'complete'
  importMessage?: string
}>()
const emit = defineEmits<{ files: [files: File[]]; imported: [session: Session] }>()
const uploadInput = ref<HTMLInputElement | null>(null)
const importMode = ref<'json' | 'media'>('media')
const jsonDragging = ref(false)

function selectSessionFiles(event: Event) {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files ?? [])
  input.value = ''
  if (!props.disabled && files.length) emit('files', files)
}

function dropSessionFiles(event: DragEvent) {
  jsonDragging.value = false
  const files = Array.from(event.dataTransfer?.files ?? [])
  if (!props.disabled && files.length) emit('files', files)
}
</script>

<template>
  <section class="consultation-import" aria-labelledby="consultation-import-title">
    <header class="import-heading">
      <h2 id="consultation-import-title"><Icon name="layers" :size="21" />咨询数据导入</h2>
      <div class="import-modes" role="group" aria-label="导入方式">
        <button type="button" :aria-pressed="importMode === 'json'" @click="importMode = 'json'">
          <Icon name="report" :size="16" />JSON 文件导入
        </button>
        <button type="button" :aria-pressed="importMode === 'media'" @click="importMode = 'media'">
          <Icon name="waveform" :size="18" />语音 / 视频解析
        </button>
      </div>
      <p v-if="importMode === 'media'" class="import-hint">
        <Icon name="info" :size="15" />{{ offline ? '本地播放，手动录入转写稿' : '视频将自动提取音轨进行转写' }}
      </p>
    </header>
    <div v-show="importMode === 'json'">
      <div :class="['json-drop-zone', { dragging: jsonDragging }]"
        @dragover.prevent="jsonDragging = !disabled" @dragleave.self="jsonDragging = false"
        @drop.prevent="dropSessionFiles">
        <Icon class="json-drop-icon" name="report" :size="34" />
        <div>
          <h3>上传咨询 JSON 文件</h3>
          <p>拖拽文件到此处，或 <button class="json-file-button" type="button" :disabled="disabled" @click="uploadInput?.click()">点击选择文件</button></p>
          <p class="json-file-limits">支持多选，单个文件最大 2 MB</p>
        </div>
        <input id="workspace-session-import" ref="uploadInput" type="file" accept=".json,application/json" hidden multiple :disabled="disabled" @change="selectSessionFiles" />
      </div>
      <p v-if="(uploadPhase ?? 'idle') !== 'idle' || importMessage" class="import-feedback" role="status">
        <span v-if="(uploadPhase ?? 'idle') !== 'idle'" class="upload-progress"><Icon :name="uploadPhase === 'uploading' ? 'clock' : 'check'" :size="14" />{{ uploadPhase === 'uploading' ? '上传中' : '完成' }}</span>
        {{ importMessage }}
      </p>
    </div>
    <MediaTranscriptImport v-show="importMode === 'media'" :disabled="disabled" :offline="offline" @imported="emit('imported', $event)" />
  </section>
</template>

<style scoped>
.consultation-import {
  margin-bottom: 16px;
  padding: 14px 18px 16px;
  border: 1px solid #dce8e0;
  border-radius: 14px;
  background: #fbfdfb;
  box-shadow: 0 7px 22px -14px #436c56;
}
.import-heading { display: flex; align-items: center; flex-wrap: wrap; gap: 10px 14px; margin-bottom: 12px; }
.import-heading h2 { display: flex; align-items: center; gap: 9px; margin: 0; padding-right: 14px; border-right: 1px solid #d5e2da; color: #19372b; font-size: 17px; }
.import-heading h2 svg { color: #227347; }
.import-modes { display: flex; gap: 6px; }
.import-modes button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 34px;
  padding: 4px 12px;
  border: 1px solid #e4ece7;
  border-radius: 9px;
  background: #f3f7f4;
  color: #465e52;
  font: inherit;
  font-size: 13px;
  cursor: pointer;
}
.import-modes button[aria-pressed='true'] { border-color: #b7dfc4; background: #e3f4e8; color: #185b36; font-weight: 650; }
.import-hint { display: flex; align-items: center; gap: 6px; margin: 0 0 0 auto; color: #496055; font-size: 13px; }
.json-drop-zone {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 22px;
  min-height: 108px;
  padding: 16px;
  border: 1px dashed #a7cbb5;
  border-radius: 9px;
  background: #f2f9f4;
  color: #233e31;
}
.json-drop-zone.dragging { border-color: #338758; background: #e2f4e8; }
.json-drop-icon { flex: none; color: #24834f; }
.json-drop-zone h3 { margin: 0 0 3px; font-size: 16px; }
.json-drop-zone p { margin: 0; font-size: 13px; }
.json-file-button { border: 0; padding: 0; background: transparent; color: #176539; font: inherit; font-weight: 650; text-decoration: underline; cursor: pointer; }
.json-file-button:disabled { opacity: .55; cursor: default; }
.json-file-limits { color: #496055; }
.import-feedback { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; margin: 10px 0 0; color: #365844; font-size: 13px; }
.upload-progress { display: inline-flex; align-items: center; gap: 5px; padding: 4px 8px; border-radius: 7px; background: #eaf5ed; }
@media (max-width: 600px) {
  .consultation-import { padding: 12px; }
  .import-heading h2 { width: 100%; border-right: 0; }
  .import-hint { margin-left: 0; }
}
</style>
