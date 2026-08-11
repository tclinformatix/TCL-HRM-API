import { test, expect } from '@playwright/test';
test.setTimeout(15 * 60 * 1000); // 15 minutes
test('Delete 440 employees', async ({ page }) => {
  // Login
  await page.goto('http://localhost:3000/auth/sign-in');

  await page
    .getByRole('textbox', { name: 'Employee ID or Email' })
    .fill('admin');

  await page
    .getByRole('textbox', { name: 'Enter your password' })
    .fill('nexorahrmuser');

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