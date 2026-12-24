import { expect, test, type Page } from '@playwright/test'

/** Every test fails on a console error, a page crash, or content wider than the screen. */
const problems = new WeakMap<Page, string[]>()
test.beforeEach(({ page }) => {
  const seen: string[] = []
  problems.set(page, seen)
  page.on('pageerror', (e) => seen.push(String(e)))
  page.on('console', (m) => { if (m.type() === 'error') seen.push(m.text()) })
})
test.afterEach(async ({ page }) => {
  expect(problems.get(page)).toEqual([])
  expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0)
})

const firstPlayer = (page: Page) => page.locator('.players button').first()

test('dashboard shows every game and four players a team', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('note')).toContainText('invented')
  await expect(page.locator('.game')).toHaveCount(6)
  for (const team of await page.locator('.team').all()) expect(await team.locator('.players > li').count()).toBeGreaterThanOrEqual(4)
  await expect(page.locator('.player.is-out').first()).toContainText('Ruled out')
})

test('filters narrow the slate and clear', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('combobox', { name: /^Status/ }).selectOption('out')
  const rows = page.locator('.players > li')
  await expect(rows.first()).toBeVisible()
  expect(await rows.count()).toBe(await page.locator('.player.is-out').count())
  await page.getByLabel('Player or team').fill('zzzz')
  await expect(page.getByText('No players match these filters.').first()).toBeVisible()
  await page.getByRole('button', { name: 'Clear filters' }).click()
  await expect(page.locator('.game')).toHaveCount(6)
})

test('player panel: line choice redraws charts, table matches bars, Escape closes', async ({ page }) => {
  await page.goto('/')
  await firstPlayer(page).click()
  const panel = page.getByRole('dialog')
  await expect(panel.getByRole('heading', { level: 1 })).toBeVisible()
  await panel.getByRole('radio', { name: '35+' }).check()
  await expect(panel.getByText('How often it goes wrong at 35+')).toBeVisible()
  const section = panel.locator('section').filter({ has: page.getByRole('heading', { name: 'Last 10 games played' }) })
  await expect(section.locator('.bar')).toHaveCount(10)
  await section.getByText('Show as table').click()
  const pra = (await section.locator('tbody td:last-child').allInnerTexts()).reverse()
  const labels = await section.locator('.bar').evaluateAll((els) => els.map((e) => e.getAttribute('aria-label') ?? ''))
  expect(pra).toHaveLength(10)
  pra.forEach((v, i) => expect(labels[i]).toContain(`${v} PRA`))
  await panel.getByRole('radio', { name: '20', exact: true }).check()
  await expect(panel.getByRole('heading', { name: 'Last 20 games played' })).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(panel).toBeHidden()
  await expect(page).not.toHaveURL(/player=/)
})

test('a player opens from the keyboard', async ({ page }) => {
  await page.goto('/')
  await firstPlayer(page).focus()
  await page.keyboard.press('Enter')
  await expect(page.getByRole('dialog')).toBeVisible()
})

for (const [path, name, floor] of [['/parlay-1', 'Parlay 1: Conservative', 70], ['/parlay-2', 'Parlay 2: Higher risk', 55]] as const) {
  test(`${name} respects its floor and explains what is missing`, async ({ page }) => {
    await page.goto(path)
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(name)
    const legs = page.getByRole('region', { name: 'Ticket legs' }).locator('tbody tr:not(.group)')
    await expect(legs.first()).toBeVisible()
    const n = await legs.count()
    expect(n).toBeGreaterThan(0)
    expect(n).toBeLessThan(20)
    for (const t of await legs.locator('td:nth-of-type(2)').allInnerTexts()) expect(parseFloat(t)).toBeGreaterThanOrEqual(floor)
    await expect(page.getByText('on purpose')).toBeVisible()
    await expect(page.getByRole('region', { name: 'Top players not on this ticket' }).locator('.reasons li').first()).toBeVisible()
    await expect(page.locator('.hero b')).toContainText('%')
  })
}

test('higher floor and whole-ticket price', async ({ page }) => {
  await page.goto('/parlay-2')
  await page.getByRole('radio', { name: '60%' }).check()
  await expect(page.locator('.ticket-head')).toContainText('60%')
  await page.getByLabel('Price the book shows for the whole ticket').fill('2500')
  await page.getByRole('button', { name: 'Check value' }).click()
  await expect(page.getByText('to break even')).toBeVisible()
})

test('a day without games says what to do', async ({ page }) => {
  await page.goto('/?date=2030-01-01')
  await expect(page.getByText('No games stored for this day')).toBeVisible()
  await page.goto('/parlay-1?date=2030-01-01')
  await expect(page.getByText('No ticket yet')).toBeVisible()
})

test('export downloads', async ({ page }) => {
  await page.goto('/parlay-1')
  const wait = page.waitForEvent('download')
  await page.getByRole('link', { name: 'CSV' }).click()
  expect((await wait).suggestedFilename()).toMatch(/^pra-.*\.csv$/)
})

for (const [path, heading] of [['/compare', 'Compare tickets'], ['/evidence', 'Model evidence'], ['/results', 'Paper results'], ['/connections', 'Data connections']] as const) {
  test(`${heading} loads`, async ({ page }) => {
    await page.goto(path)
    await expect(page.getByRole('heading', { level: 1, name: heading })).toBeVisible()
    await expect(page.locator('main table').first()).toBeAttached()
  })
}
