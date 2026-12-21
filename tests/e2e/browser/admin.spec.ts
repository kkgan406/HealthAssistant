import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

async function connect(page: Page, role: string) {
  await page.goto('/admin')
  await page.getByRole('button', { name: role, exact: true }).click()
  await page.getByLabel('后台访问令牌').fill('synthetic-admin-test')
  await page.getByRole('button', { name: '验证并进入' }).click()
}

test('FR-09 / T21 · previews a draft and confirms publishing with the displayed active version', async ({ page }) => {
  const version = {
    document_id: 'synthetic-draft', title: '合成待审核资料', version: 'v2', source_key: 'synthetic-source',
    status: 'draft', source: '合成来源', superseded_by: null, audience: 'general',
  }
  const active = { ...version, document_id: 'synthetic-active', title: '合成在用资料', version: 'v1', status: 'published' }
  await page.route(/\/admin\/knowledge(?:\?|$)/, (route) =>
    route.fulfill({ json: { items: [version, active] } }))
  await page.route('**/api/v1/admin/knowledge/synthetic-draft', (route) =>
    route.fulfill({ json: {
      ...version, blocked_for_public_use: false, index: { indexed_chunks: 1, total_chunks: 1, ready: true },
      chunks: [{ chunk_id: 'synthetic-chunk', section: '演示小节', content: '合成审核原文。' }],
    } }))
  const submissions: object[] = []
  await page.route('**/api/v1/admin/knowledge/synthetic-draft/actions', (route) => {
    submissions.push(route.request().postDataJSON())
    version.status = version.status === 'draft' ? 'reviewed' : 'published'
    return route.fulfill({ json: { document_id: version.document_id, status: version.status } })
  })
  await connect(page, '知识审核')
  await page.getByRole('button', { name: '合成待审核资料' }).click()
  await expect(page.getByText('合成审核原文。')).toBeVisible()
  await page.getByRole('button', { name: '审核通过', exact: true }).click()
  await page.getByRole('button', { name: '确认操作' }).click()
  await page.getByRole('button', { name: '发布版本', exact: true }).click()
  await expect(page.getByText('当前在用版本 v1')).toBeVisible()
  expect(submissions).toEqual([{ action: 'review' }])
  await page.getByRole('button', { name: '确认操作' }).click()
  await expect(page.getByText('操作已完成。')).toBeVisible()
  expect(submissions).toEqual([{ action: 'review' }, {
    action: 'publish', expected_published_id: 'synthetic-active',
  }])
})

test('FR-09 / T23 · confirms model stop and shows alerts and audit', async ({ page }) => {
  let version = 0
  let enabled = true
  await page.route('**/api/v1/admin/model-control', (route) => {
    if (route.request().method() === 'PUT') {
      expect(route.request().postDataJSON()).toEqual({ enabled: false, expected_version: 0 })
      enabled = false
      version = 1
    }
    return route.fulfill({ json: { enabled, version } })
  })
  await page.route('**/api/v1/admin/metrics', (route) => route.fulfill({ json: {
    scope: 'process', window_minutes: 5, alert_threshold: 3,
    counts: [], alerts: [{ kind: 'tool', name: 'orders.plan', failures: 3 }],
  } }))
  await page.route('**/api/v1/admin/audit/knowledge*', (route) => route.fulfill({ json: {
    items: [{ event_id: 1, action: 'publish', document_id: 'synthetic-audit-item', created_at: '2026-12-18T00:00:00Z' }],
    next_before_event_id: null,
  } }))
  await page.route('**/api/v1/admin/model-control/events*', (route) =>
    route.fulfill({ json: { items: [], next_before_version: null } }))
  await connect(page, '运行监控')
  await expect(page.getByText('orders.plan')).toBeVisible()
  await expect(page.getByText('synthetic-audit-item')).toBeVisible()
  await page.getByRole('button', { name: '停用外部模型' }).click()
  expect(enabled).toBe(true)
  await page.getByRole('button', { name: '确认停用' }).click()
  await expect(page.getByText('外部模型已停用')).toBeVisible()
  await page.getByRole('button', { name: '退出后台' }).click()
  await expect(page.getByText('synthetic-audit-item')).toHaveCount(0)
})

test('FR-09 · a role refusal leaves privileged controls hidden', async ({ page }) => {
  await page.route('**/api/v1/admin/knowledge*', (route) => route.fulfill({ status: 403, json: {} }))
  await connect(page, '知识审核')
  await expect(page.getByRole('alert')).toContainText('当前令牌没有所选角色的权限')
  await expect(page.getByRole('button', { name: '导入草稿' })).toHaveCount(0)
})
