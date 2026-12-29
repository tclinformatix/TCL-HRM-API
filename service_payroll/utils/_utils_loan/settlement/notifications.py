"""Telling people about a settlement. Never raises: a notice must not undo a payment."""

import logging

from notification.utils.service import notification_service

logger = logging.getLogger(__name__)


def admin_link(settlement):
    return notification_service.generate_link(
        f'loan/loan-repayments/settlements/{settlement.pk}'
        f'?company={settlement.loan.employee.employee_company_id}')


def own_link(settlement):
    return notification_service.generate_link(
        f'loan/my-loans/settlements/{settlement.pk}'
        f'?company={settlement.loan.employee.employee_company_id}')


def send(settlement, employee_id, title, description, link):
    if not employee_id:
        return
    try:
        notification = notification_service.create_notification(
            title=title, description=description, link=link,
            company=settlement.loan.employee.employee_company)
        notification_service.send_to_user(notification, employee_id)
    except Exception:
        logger.exception('Could not send a notification for loan settlement %s', settlement.pk)


def tell_employee_and_creator(settlement, title, own_text, admin_text):
    employee = settlement.loan.employee
    send(settlement, employee.employee_id, title, own_text, own_link(settlement))
    if settlement.created_by_id and settlement.created_by_id != employee.pk:
        send(settlement, settlement.created_by.employee_id, title, admin_text,
             admin_link(settlement))


def payment_received(settlement, receipt):
    loan = settlement.loan
    left = ('Your loan is now fully paid.' if loan.status == 'COMPLETED'
            else f'{loan.remaining_balance} is left to repay.')
    name = f'{loan.employee.employee_full_name()} ({loan.employee.employee_id})'
    tell_employee_and_creator(
        settlement, 'Loan Payment Received',
        f'Your payment of {receipt.amount} was received on {receipt.receipt_date}. {left}',
        f'A payment of {receipt.amount} from {name} was received on {receipt.receipt_date}.')


def payment_voided(settlement, receipt):
    loan = settlement.loan
    name = f'{loan.employee.employee_full_name()} ({loan.employee.employee_id})'
    tell_employee_and_creator(
        settlement, 'Loan Payment Voided',
        f'Your payment of {receipt.amount} was voided: {receipt.void_reason}. '
        f'{loan.remaining_balance} is owed on your loan.',
        f'The payment of {receipt.amount} from {name} was voided: {receipt.void_reason}.')
