import { expect, test } from '@playwright/test'

test('T16/T18/T27 · grants, confirms, uses and clears a profile independently of orders', async ({ page }) => {
  let granted = false
  let consentVersion = 0
  let version = 0
  let fields: Record<string, string | null> = {}
  const thread = '00000000-0000-4000-8000-000000000011'
  await page.route('**/api/v1/conversations', (route) => route.fulfill({ status: 201, json: { thread_id: thread } }))
  await page.route('**/api/v1/consents/order_personalization', (route) =>
    route.fulfill({ json: { scope: 'order_personalization', granted: false, version: 0 } }))
  await page.route('**/api/v1/consents/long_term_profile', async (route) => {
    if (route.request().method() === 'PUT') {
      const payload = route.request().postDataJSON()
      expect(payload.expected_version).toBe(consentVersion)
      granted = payload.granted
      consentVersion++
      if (!granted) fields = {}
    }
    await route.fulfill({ json: { scope: 'long_term_profile', granted, version: consentVersion } })
  })
  await page.route(/\/api\/v1\/profile(?:\?|$)/, async (route) => {
    expect(granted).toBe(true)
    if (route.request().method() === 'PATCH') {
      const payload = route.request().postDataJSON()
      expect(payload).toEqual({
        consent_version: consentVersion, expected_version: version,
        confirmed: true, fields: { age_band: '18_64', allergy_status: 'unknown' },
      })
      fields = payload.fields
      version++
    } else if (route.request().method() === 'DELETE') {
      expect(new URL(route.request().url()).searchParams.get('expected_version')).toBe(String(version))
      fields = {}
      await route.fulfill({ json: { status: 'deleted', version: ++version } })
      return
    }
    await route.fulfill({ json: { version, consent_version: consentVersion, fields } })
  })
  await page.route(`**/api/v1/conversations/${thread}/messages`, async (route) => {
    expect(route.request().postDataJSON().use_profile).toBe(true)
    await route.fulfill({ json: {
      status: 'completed', message: '已处理本轮资料查询。',
      lookup: { kind: 'knowledge', status: 'completed', evidence: [
        { evidence_id: '00000000-0000-4000-8000-000000000012', title: '合成成人引用',
          audience: 'adult', source: '合成来源', version: 'v1' },
        { evidence_id: '00000000-0000-4000-8000-000000000013', title: '合成通用引用',
          audience: 'general', source: '合成来源', version: 'v1' },
      ] },
    } })
  })
  await page.goto('/')
  await page.getByRole('button', { name: '连接会话' }).click()
  await page.getByLabel('访问令牌').fill('synthetic-profile-token')
  await page.getByRole('button', { name: '验证并连接' }).click()
  await page.getByRole('button', { name: '授权长期画像' }).click()
  await page.getByLabel('年龄段').selectOption('18_64')
  await page.getByLabel('过敏自述').selectOption('unknown')
  await expect(page.getByRole('button', { name: '保存画像' })).toBeDisabled()
  await page.getByLabel('我确认以上画像信息').check()
  await page.getByRole('button', { name: '保存画像' }).click()
  await page.getByLabel('本轮使用画像').check()
  await page.getByLabel('描述问题').fill('什么是合成索引？')
  await page.getByRole('button', { name: '发送', exact: true }).click()
  await expect(page.getByText('合成成人引用')).toBeVisible()
  await page.getByRole('button', { name: '删除画像', exact: true }).click()
  await page.getByRole('button', { name: '确认删除画像' }).click()
  await expect(page.getByText('合成成人引用')).toHaveCount(0)
  await expect(page.getByText('合成通用引用')).toBeVisible()
  await expect(page.getByLabel('本轮使用画像')).toHaveCount(0)
  await expect(page.getByLabel('过敏自述')).toHaveValue('')
  await page.getByRole('button', { name: '撤回画像授权' }).click()
  await expect(page.getByRole('button', { name: '授权长期画像' })).toBeVisible()
  await expect(page.getByRole('button', { name: '授权订单查询' })).toBeVisible()
})
