<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { ApiError, deleteProfile, loadProfile, loadProfileConsent, updateProfile, updateProfileConsent } from './api'
import type { components } from './api-schema'
import { confirmedChanges } from './profile'
import type { Profile, ProfileFields } from './profile'

const props = defineProps<{ token: string; disabled: boolean }>()
const emit = defineEmits<{ availability: [available: boolean] }>()
type Consent = components['schemas']['ConsentResponse']
const consent = shallowRef<Consent | null>(null)
const snapshot = shallowRef<Profile | null>(null)
const age = ref<NonNullable<ProfileFields['age_band']> | ''>('')
const allergy = ref<NonNullable<ProfileFields['allergy_status']> | ''>('')
const confirmed = ref(false)
const confirmingDeletion = ref(false)
const busy = ref(false)
const status = ref('')
const failure = ref('')
let pending: AbortController | null = null

const changes = computed(() => confirmedChanges(snapshot.value?.fields ?? {}, {
  age_band: age.value || null, allergy_status: allergy.value || null,
}))
const changed = computed(() => Object.keys(changes.value).length > 0)
const hasFields = computed(() => Boolean(snapshot.value?.fields.age_band || snapshot.value?.fields.allergy_status))
const locked = computed(() => busy.value || props.disabled)

function present(next: Profile | null) {
  snapshot.value = next
  age.value = next?.fields.age_band ?? ''
  allergy.value = next?.fields.allergy_status ?? ''
  confirmed.value = false
  confirmingDeletion.value = false
  emit('availability', next?.fields.age_band === '18_64' || next?.fields.age_band === '65_plus')
}

async function run(operation: (signal: AbortSignal) => Promise<void>) {
  if (pending) return
  const controller = new AbortController()
  pending = controller
  busy.value = true
  failure.value = ''
  status.value = ''
  try {
    await operation(controller.signal)
  } catch (error) {
    if (controller.signal.aborted) return
    present(null)
    if (error instanceof ApiError && [401, 403, 409].includes(error.status)) {
      consent.value = null
      failure.value = '画像或授权状态已变化，请重新读取。'
    } else {
      failure.value = '暂时无法确认画像状态，请重新读取。'
    }
  } finally {
    if (pending === controller) {
      pending = null
      busy.value = false
    }
  }
}

async function readFields(current: Consent, signal: AbortSignal) {
  if (!current.granted) return
  const next = await loadProfile(props.token, signal)
  if (signal.aborted) return
  if (next.consent_version !== current.version) throw new ApiError(409)
  present(next)
}

function refresh() {
  return run(async (signal) => {
    consent.value = null
    present(null)
    const current = await loadProfileConsent(props.token, signal)
    if (signal.aborted) return
    consent.value = current
    await readFields(current, signal)
  })
}

function changeConsent() {
  const previous = consent.value
  if (!previous || locked.value) return
  return run(async (signal) => {
    present(null)
    consent.value = null
    const current = await updateProfileConsent(props.token, {
      granted: !previous.granted, expected_version: previous.version,
    }, signal)
    if (signal.aborted) return
    consent.value = current
    await readFields(current, signal)
    if (!signal.aborted && !current.granted) status.value = '已撤回画像授权并清除主库画像。'
  })
}

function save() {
  const current = snapshot.value
  if (!current || locked.value || !confirmed.value || !changed.value) return
  return run(async (signal) => {
    emit('availability', false)
    const next = await updateProfile(props.token, {
      confirmed: true, consent_version: current.consent_version,
      expected_version: current.version, fields: changes.value,
    }, signal)
    if (signal.aborted) return
    if (next.consent_version !== current.consent_version) throw new ApiError(409)
    present(next)
    status.value = '已保存画像。'
  })
}

function confirmDelete() {
  const current = snapshot.value
  if (!current || locked.value || !confirmingDeletion.value) return
  return run(async (signal) => {
    present(null)
    const removed = await deleteProfile(props.token, current.version, signal)
    if (signal.aborted) return
    present({ ...current, version: removed.version, fields: {}, source: null, confirmed_at: null })
    status.value = '已从主库删除画像。'
  })
}

onMounted(refresh)
onBeforeUnmount(() => pending?.abort())
</script>

<template>
  <section class="side-card profile-card" aria-labelledby="profile-heading">
    <h2 id="profile-heading">本人画像</h2>
    <p>{{ consent?.granted ? '已授权保存本人确认的画像。' : consent ? '尚未授权长期保存画像。' : '画像授权状态待确认。' }}</p>
    <p v-if="status" role="status">{{ status }}</p>
    <p v-if="failure" class="notice" role="alert">{{ failure }}</p>
    <button v-if="consent" class="button secondary" type="button" :disabled="locked" @click="changeConsent">
      {{ consent.granted ? '撤回画像授权' : '授权长期画像' }}
    </button>
    <button v-if="!consent || failure" class="button secondary" type="button" :disabled="locked" @click="refresh">
      重新读取画像
    </button>

    <form v-if="snapshot" class="profile-form" @submit.prevent="save">
      <label for="profile-age">年龄段</label>
      <select id="profile-age" v-model="age" :disabled="locked" @change="confirmed = false">
        <option value="">未填写</option>
        <option value="under_18">未满 18 岁</option>
        <option value="18_64">18–64 岁</option>
        <option value="65_plus">65 岁及以上</option>
      </select>
      <label for="profile-allergy">过敏自述</label>
      <select id="profile-allergy" v-model="allergy" :disabled="locked" @change="confirmed = false">
        <option value="">未填写</option>
        <option value="unknown">不确定</option>
        <option value="none_reported">未报告过敏</option>
        <option value="reported">自述有过敏</option>
      </select>
      <label class="checkbox-label">
        <input v-model="confirmed" type="checkbox" :disabled="locked || !changed">
        我确认以上画像信息
      </label>
      <div class="profile-actions">
        <button class="button primary" type="submit" :disabled="locked || !changed || !confirmed">保存画像</button>
        <button v-if="hasFields" class="button secondary" type="button" :disabled="locked || confirmingDeletion" @click="confirmingDeletion = true">
          删除画像
        </button>
      </div>
      <div v-if="confirmingDeletion" class="profile-confirm">
        <p>删除已保存的年龄段和过敏自述？</p>
        <div class="profile-actions">
          <button class="button secondary" type="button" :disabled="locked" @click="confirmDelete">确认删除画像</button>
          <button class="button secondary" type="button" :disabled="locked" @click="confirmingDeletion = false">取消</button>
        </div>
      </div>
    </form>
  </section>
</template>
