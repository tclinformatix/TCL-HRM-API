"""
Settling a loan outside payroll.

``quote``     what is owed on a given day, and how a payment splits. Reads only.
``schedule``  what a payment does to the installments that are left, and undoing it.
``arrears``   taking a payment off shortfalls payroll already carried forward.
``conflicts`` payroll runs already calculated for the same loan.
``receipts``  recording and voiding money: the only code here that moves a balance.
``workflow``  the request around it: create, submit, cancel, close short.
``closing``   closing a settlement when payroll clears the loan first.
``signatory_handler``  ERP's approval decisions.
"""
