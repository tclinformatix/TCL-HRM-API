import { test, expect } from '@playwright/test';

// Credentials come from the environment, never from this file:
//   E2E_ADMIN_USERNAME=... E2E_ADMIN_PASSWORD=... npx playwright test delete-300-employees
const ADMIN_USERNAME = process.env.E2E_ADMIN_USERNAME;
const ADMIN_PASSWORD = process.env.E2E_ADMIN_PASSWORD;
test.setTimeout(15 * 60 * 1000); // 15 minutes
test('Delete 440 employees', async ({ page }) => {
  test.skip(!ADMIN_USERNAME || !ADMIN_PASSWORD, 'Set E2E_ADMIN_USERNAME and E2E_ADMIN_PASSWORD.');
  // Login
  await page.goto('http://localhost:3000/auth/sign-in');

  await page
    .getByRole('textbox', { name: 'Employee ID or Email' })
    .fill(ADMIN_USERNAME);

  await page
    .getByRole('textbox', { name: 'Enter your password' })
    .fill(ADMIN_PASSWORD);

  await page.getByRole('button', { name: 'Sign In' }).click();

  // Navigate to Employee List
  await page.getByRole('button', { name: 'Employees' }).click();
  await page.getByRole('menuitem', { name: 'Employee List' }).click();

  await page.waitForLoadState('networkidle');

  for (let i = 1; i <= 430; i++) {
    try {
      console.log(`Deleting employee ${i}...`);

      // Open action menu for first employee
      await page
        .getByRole('cell', { name: 'View Employee Edit Employee' })
        .first()
        .click();

      // Click Delete Employee
      await page
        .getByRole('button', { name: 'Delete Employee' })
        .first()
        .click();

      // Confirm Delete
      await page
        .getByRole('button', { name: 'Delete Employee' })
        .last()
        .click();

      // Wait for delete request and table refresh
      await page.waitForTimeout(1500);

      console.log(`Deleted employee ${i}`);
    } catch (error) {
      console.log(`Stopped after ${i - 1} employees`);
      console.log(error);
      break;
    }
  }
});