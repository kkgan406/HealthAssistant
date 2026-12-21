<script setup lang="ts">
import { computed, ref } from 'vue'
import { ISSUE_CATEGORIES, pendingIssueCategory } from './turnIssue'
import type { IssueCategory } from './turnIssue'

const props = defineProps<{ disabled: boolean; saved?: IssueCategory; error?: string }>()
const emit = defineEmits<{ submitIssue: [category: IssueCategory] }>()
const selected = ref(props.saved ?? '')
const pending = computed(() => pendingIssueCategory(selected.value, props.saved))

function submit() {
  if (!props.disabled && pending.value) emit('submitIssue', pending.value)
}
</script>

<template>
  <details class="turn-issue">
    <summary>反馈问题</summary>
    <form @submit.prevent="submit">
      <label>
        问题类别
        <select v-model="selected" :disabled="disabled">
          <option value="" disabled>选择类别</option>
          <option v-for="(label, value) in ISSUE_CATEGORIES" :key="value" :value="value">{{ label }}</option>
        </select>
      </label>
      <button class="button secondary" type="submit" :disabled="disabled || !pending">提交反馈</button>
      <p v-if="error" class="notice" role="alert">{{ error }}</p>
      <p v-else-if="saved && selected === saved" class="muted-note" role="status">反馈已保存。</p>
    </form>
  </details>
</template>
