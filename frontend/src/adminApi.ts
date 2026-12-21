import { request } from './api'
import type { components } from './api-schema'

type Schemas = components['schemas']
const root = '/api/v1/admin'
const knowledge = `${root}/knowledge`
const model = `${root}/model-control`

export function versions(token: string, signal: AbortSignal, source = '', offset = 0, limit = 40) {
  const params = new URLSearchParams({ limit: String(limit), offset: String(offset) })
  if (source) params.set('source_key', source)
  return request<Schemas['KnowledgeVersions']>(`${knowledge}?${params}`, { token, signal })
}

export function previewVersion(token: string, id: string, signal: AbortSignal) {
  return request<Schemas['KnowledgePreview']>(`${knowledge}/${encodeURIComponent(id)}`, { token, signal })
}

export function importVersion(token: string, body: Schemas['KnowledgeDraft'], signal: AbortSignal) {
  return request<Schemas['PublicationResponse']>(knowledge, { token, signal, method: 'POST', body })
}

export function applyPublication(token: string, id: string, body: Schemas['PublicationRequest'], signal: AbortSignal) {
  return request<Schemas['PublicationResponse']>(`${knowledge}/${encodeURIComponent(id)}/actions`, {
    token, signal, method: 'POST', body,
  })
}

export function modelState(token: string, signal: AbortSignal) {
  return request<Schemas['ModelControlState']>(model, { token, signal })
}

export function updateModelState(token: string, body: Schemas['ModelControlUpdate'], signal: AbortSignal) {
  return request<Schemas['ModelControlState']>(model, { token, signal, method: 'PUT', body })
}

export function metrics(token: string, signal: AbortSignal) {
  return request<Schemas['MetricsSnapshot']>(`${root}/metrics`, { token, signal })
}

export function knowledgeAudit(token: string, signal: AbortSignal, before?: number) {
  const query = before === undefined ? '' : `?before_event_id=${before}`
  return request<Schemas['KnowledgeAuditPage']>(`${root}/audit/knowledge${query}`, { token, signal })
}

export function modelAudit(token: string, signal: AbortSignal, before?: number) {
  const query = before === undefined ? '' : `?before_version=${before}`
  return request<Schemas['ModelControlPage']>(`${model}/events${query}`, { token, signal })
}
