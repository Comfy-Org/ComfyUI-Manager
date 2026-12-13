/**
 * E2E tests: UI-driven install/uninstall effect verification.
 *
 * Contract: LEGACY UI tests must drive the action via UI elements (no direct API calls).
 * Effect is observed through backend state (the reserved actions, the installed list) and/or UI badges.
 *
 * Requires ComfyUI running with --enable-manager-legacy-ui on PORT.
 * Test pack: ComfyUI_SigmoidOffsetScheduler (ltdrdata's test pack).
 */

import { test, expect, type Page } from '@playwright/test';
import { waitForComfyUI, openManagerMenu, clickMenuButton } from './helpers';

const PACK_ID = 'ComfyUI_SigmoidOffsetScheduler';
const PACK_CNR_ID = 'comfyui_sigmoidoffsetscheduler';
const PACK_TITLE = 'Sigmoid Offset Scheduler';
const JSON_HEADERS = { 'Content-Type': 'application/json' };

async function isPackInstalled(page: Page): Promise<boolean> {
  const resp = await page.request.get('/v2/customnode/installed');
  if (!resp.ok()) return false;
  const data = await resp.json();
  for (const pkg of Object.values<unknown>(data)) {
    if (
      pkg &&
      typeof pkg === 'object' &&
      (pkg as { cnr_id?: string }).cnr_id?.toLowerCase() === PACK_CNR_ID
    ) {
      return true;
    }
  }
  return false;
}

async function reservedPacks(page: Page): Promise<Record<string, { kind: string; version: string | null }>> {
  const resp = await page.request.get('/v2/manager/reserved');
  expect(resp.ok(), `GET /v2/manager/reserved answered ${resp.status()}`).toBe(true);
  return (await resp.json()).reserved;
}

async function cancelAllReservations(page: Page): Promise<void> {
  for (const id of Object.keys(await reservedPacks(page))) {
    await page.request.post('/v2/manager/reserved/cancel', {
      data: JSON.stringify({ id }),
      headers: JSON_HEADERS,
    });
  }
  expect(await reservedPacks(page)).toEqual({});
}

async function restartServer(page: Page): Promise<void> {
  const answers = async () => {
    const resp = await page.request.get('/system_stats', { timeout: 5_000 }).catch(() => null);
    return !!resp && resp.ok();
  };
  await page.request.post('/v2/manager/reboot', { headers: JSON_HEADERS, timeout: 10_000 }).catch(() => {});
  await expect
    .poll(answers, {
      timeout: 60_000,
      intervals: [500],
      message: 'the server kept answering /system_stats — POST /v2/manager/reboot did not restart it',
    })
    .toBe(false);
  await expect
    .poll(answers, {
      timeout: 240_000,
      intervals: [2_000],
      message: 'the restarted server never answered /system_stats again (it applies the reserved actions and boots twice)',
    })
    .toBe(true);
  await page.goto('/');
  await waitForComfyUI(page);
}

async function openGridAtPack(page: Page, filter: string): Promise<void> {
  await openManagerMenu(page);
  await clickMenuButton(page, 'Custom Nodes Manager');
  await page.waitForSelector('#cn-manager-dialog', { timeout: 15_000 });
  await expect(page.locator('.tg-body .tg-row').first()).toBeVisible({ timeout: 30_000 });

  const filterSelect = page.locator('select.cn-manager-filter').first();
  await expect(filterSelect).toBeVisible({ timeout: 5_000 });
  await filterSelect.selectOption({ value: filter });

  const searchInput = page
    .locator('.cn-manager-keywords, input[type="search"], input[type="text"][placeholder*="earch"]')
    .first();
  await expect(searchInput).toBeVisible({ timeout: 5_000 });
  await searchInput.fill(PACK_TITLE);
  await expect
    .poll(async () => page.locator('.tg-body .tg-row').count(), { timeout: 10_000 })
    .toBeLessThanOrEqual(5);
  await expect(page.locator('.tg-body .tg-row', { hasText: PACK_TITLE }).first()).toBeVisible({ timeout: 10_000 });
}

test.describe('UI-driven install/uninstall', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto('/');
    await waitForComfyUI(page);
    await cancelAllReservations(page);
  });

  test.afterEach(async ({ page }) => {
    await cancelAllReservations(page);
  });

  test('LB1 Install button reserves the install and Cancel takes it back', async ({ page }) => {
    test.setTimeout(360_000);
    await page.request.post('/v2/manager/queue/reset', { headers: JSON_HEADERS });

    if (await isPackInstalled(page)) {
      const queueResp = await page.request.post('/v2/manager/queue/batch', {
        data: JSON.stringify({
          batch_id: 'lb1-setup-uninstall',
          uninstall: [{
            id: PACK_ID,
            ui_id: 'lb1-setup-uninstall',
            version: '1.0.1',
            selected_version: 'latest',
            mode: 'local',
            channel: 'default',
          }],
        }),
        headers: JSON_HEADERS,
      });
      expect(queueResp.ok()).toBe(true);
      await page.request.post('/v2/manager/queue/start', { headers: JSON_HEADERS });
      await expect
        .poll(async () => (await reservedPacks(page))[PACK_CNR_ID]?.kind, { timeout: 60_000 })
        .toBe('uninstall');
      await restartServer(page);
      expect(
        await isPackInstalled(page),
        'setup: the start did not uninstall the pack, so the Install row cannot be reached — ' +
        'check the reserved-actions result in user/__manager/reserved-actions-result.json',
      ).toBe(false);
    }

    await openGridAtPack(page, 'not-installed');
    const installButtons = page.locator('.tg-body button[mode="install"]');
    const installCountBefore = await installButtons.count();
    expect(installCountBefore, 'no Install button in the filtered result').toBeGreaterThan(0);

    await installButtons.first().click();
    // Version selector dialog appears
    const selectBtn = page.locator('.comfy-modal button:has-text("Select")').first();
    await selectBtn.waitFor({ timeout: 10_000 });
    await selectBtn.click();

    await expect
      .poll(async () => (await reservedPacks(page))[PACK_CNR_ID]?.kind, { timeout: 120_000 })
      .toBe('install');

    const reservedCell = page.locator('.tg-body .cn-reserved');
    await expect(reservedCell).toHaveText('Install scheduled', { timeout: 30_000 });
    await expect(page.locator('.tg-body .cn-btn-cancel')).toHaveCount(1);
    await expect(installButtons).toHaveCount(installCountBefore - 1);
    const restartButton = page.locator('#cn-manager-dialog .cn-manager-restart').last();
    await expect(restartButton).toBeVisible();
    await expect(page.locator('#cn-manager-dialog .cn-manager-reserved').last()).toHaveText('The actions are scheduled. Restart ComfyUI to carry them out, then refresh the browser.');
    await expect(page.locator('#cn-manager-dialog .cn-manager-message').last()).toHaveText('');

    const reserved = await reservedPacks(page);
    expect(Object.keys(reserved)).toEqual([PACK_CNR_ID]);
    expect(reserved[PACK_CNR_ID].kind).toBe('install');
    expect(typeof reserved[PACK_CNR_ID].version).toBe('string');
    expect(await isPackInstalled(page)).toBe(false);

    await page.reload();
    await waitForComfyUI(page);
    await openGridAtPack(page, 'not-installed');
    await expect(page.locator('#cn-manager-dialog .cn-manager-restart').last()).toBeVisible();
    await expect(page.locator('.tg-body .cn-reserved')).toHaveText('Install scheduled');

    await page.locator('.tg-body .cn-btn-cancel').click();
    await expect(page.locator('.tg-body .cn-reserved')).toHaveCount(0, { timeout: 30_000 });
    await expect(page.locator('.tg-body button[mode="install"]')).toHaveCount(installCountBefore);
    await expect(page.locator('#cn-manager-dialog .cn-manager-restart').last()).toBeHidden();
    await expect(page.locator('#cn-manager-dialog .cn-manager-reserved').last()).toHaveText('');
    expect(await reservedPacks(page)).toEqual({});
  });

  test('LB2 Uninstall button reserves the uninstall and deletes nothing', async ({ page }) => {
    test.setTimeout(420_000);
    await page.request.post('/v2/manager/queue/reset', { headers: JSON_HEADERS });

    if (!(await isPackInstalled(page))) {
      const queueResp = await page.request.post('/v2/manager/queue/batch', {
        data: JSON.stringify({
          batch_id: 'lb2-setup-install',
          install: [{
            id: PACK_ID,
            ui_id: 'lb2-setup-install',
            version: '1.0.1',
            selected_version: 'latest',
            mode: 'remote',
            channel: 'default',
          }],
        }),
        headers: JSON_HEADERS,
      });
      expect(queueResp.ok()).toBe(true);
      expect((await queueResp.json()).failed ?? []).toEqual([]);
      await page.request.post('/v2/manager/queue/start', { headers: JSON_HEADERS });
      await expect
        .poll(async () => (await reservedPacks(page))[PACK_CNR_ID]?.kind, { timeout: 120_000 })
        .toBe('install');
      await restartServer(page);
      expect(
        await isPackInstalled(page),
        'setup: the start did not install the reserved pack — check ' +
        'user/__manager/reserved-actions-result.json and the server log',
      ).toBe(true);
      expect(await reservedPacks(page)).toEqual({});
    }

    await openGridAtPack(page, 'installed');
    const uninstallBtn = page.locator('.tg-body button[mode="uninstall"]').first();
    await expect(uninstallBtn).toBeVisible({ timeout: 5_000 });

    await uninstallBtn.click();

    // A confirmation dialog appears — custom-nodes-manager.js uses
    // `customConfirm` (PrimeVue p-dialog), not `.comfy-modal`. The dialog
    // is the last-opened one (on top of manager-menu + CustomNodes dialogs);
    // its Confirm button accessible name has a leading space (icon + text),
    // so match by visible text substring rather than exact name.
    const confirmDialog = page.locator('dialog[open], [role="dialog"]').last();
    const confirmBtn = confirmDialog.locator('button:has-text("Confirm"), button:has-text("Yes"), button:has-text("OK")').first();
    if (await confirmBtn.isVisible({ timeout: 5_000 }).catch(() => false)) {
      await confirmBtn.click();
    }

    await expect
      .poll(async () => (await reservedPacks(page))[PACK_CNR_ID]?.kind, { timeout: 120_000 })
      .toBe('uninstall');

    await expect(page.locator('.tg-body .cn-reserved')).toHaveText('Uninstall scheduled', { timeout: 30_000 });
    await expect(page.locator('.tg-body .cn-btn-cancel')).toHaveCount(1);
    await expect(page.locator('#cn-manager-dialog .cn-manager-restart').last()).toBeVisible();
    expect(await reservedPacks(page)).toEqual({ [PACK_CNR_ID]: { kind: 'uninstall', version: null } });
    expect(await isPackInstalled(page)).toBe(true);
  });
});
