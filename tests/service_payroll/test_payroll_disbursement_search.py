"""
Paging, state filters and fuzzy search on the payroll disbursement lists.

* **Part-paid and unpaid are separate filters** inside "To Pay", and every state is
  filtered in the database, so a page of a large run costs one page of rows.
* **``counts`` is the whole run**, whatever the filter, so each tab can show its size.
* **Search is the employee list's search** — "toton" finds Tutan, a pasted ID ranks first,
  a location name narrows to that site — on records, payments and holds; runs are
  searched by name the same way.
* **Lists that predate paging still answer in full** when no page is asked for: the
  disbursement window and the records sheet need the whole run.
"""

from rest_framework import status

from employee.models import EmployeeBasicInformation

from .test_partial_disbursement import _PartialFixture

BASE = '/api/service_payroll/payroll/disbursement'


class _SearchFixture(_PartialFixture):

    def setUp(self):
        super().setUp()
        # A real name on one of them, for the phonetic match. The search columns are kept
        # by a database trigger, so an ordinary update is enough.
        EmployeeBasicInformation.objects.filter(pk=self.no_account.pk).update(
            employee_first_name='Tutan', employee_last_name='Roy')

    def _get(self, url):
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        return response.data

    def _records(self, **params):
        query = '&'.join(f'{k}={v}' for k, v in params.items())
        return self._get(f'{BASE}/{self.run.pk}/records/?{query}')

    @staticmethod
    def _codes(data):
        return [row['employee_id'] for row in data['results']]


class RecordStateTests(_SearchFixture):

    def setUp(self):
        super().setUp()
        self._pay(['ADV001'], {'ADV001': '8500'})

    def test_part_paid_and_unpaid_are_separate_filters(self):
        self.assertEqual(self._codes(self._records(state='partial')), ['ADV001'])
        self.assertEqual(self._codes(self._records(state='unpaid')), ['ADV002', 'ADV003', 'ADV004'])
        self.assertEqual(self._codes(self._records(state='payable')),
                         ['ADV001', 'ADV002', 'ADV003', 'ADV004'])

    def test_a_held_salary_is_neither_unpaid_nor_part_paid(self):
        self.client.post(f'{BASE}/{self.run.pk}/hold/',
                         {'employee_ids': ['ADV001'], 'reason': 'Clearance'}, format='json')
        self.assertEqual(self._codes(self._records(state='partial')), [])
        self.assertEqual(self._codes(self._records(state='held')), ['ADV001'])
        self.assertNotIn('ADV001', self._codes(self._records(state='payable')))

    def test_counts_cover_the_whole_run_whatever_the_filter(self):
        self._pay(['ADV002'])
        counts = self._records(state='partial', search='nobody-matches')['counts']
        self.assertEqual(counts, {'payable': 3, 'unpaid': 2, 'partial': 1,
                                  'held': 0, 'paid': 1, 'all': 4})

    def test_the_location_filter_uses_the_payroll_location(self):
        data = self._records(state='all', location_id=self.site.pk)
        self.assertEqual(self._codes(data), ['ADV002', 'ADV003'])


class RecordPagingTests(_SearchFixture):

    def test_a_page_is_asked_for_and_given(self):
        data = self._records(state='all', page=1, page_size=2)
        self.assertEqual(data['count'], 4)
        self.assertEqual(data['total_pages'], 2)
        self.assertEqual(self._codes(data), ['ADV001', 'ADV002'])
        self.assertIn('counts', data)
        second = self._records(state='all', page=2, page_size=2)
        self.assertEqual(self._codes(second), ['ADV003', 'ADV004'])

    def test_without_a_page_the_whole_run_comes_back(self):
        data = self._records(state='all')
        self.assertEqual(data['count'], 4)
        self.assertNotIn('total_pages', data)


class RecordSearchTests(_SearchFixture):

    def test_a_misspelt_name_is_found_by_sound(self):
        self.assertEqual(self._codes(self._records(search='toton', page=1)), ['ADV003'])

    def test_a_pasted_id_ranks_first(self):
        self.assertEqual(self._codes(self._records(search='ADV002', page=1))[0], 'ADV002')

    def test_a_location_name_narrows_to_that_site(self):
        self.assertEqual(sorted(self._codes(self._records(search='mirpur', page=1))),
                         ['ADV002', 'ADV003'])

    def test_words_must_all_match(self):
        self.assertEqual(self._codes(self._records(search='tutan mirpur', page=1)), ['ADV003'])
        self.assertEqual(self._codes(self._records(search='tutan gulshan-nowhere', page=1)), [])

    def test_search_without_a_page_filters_the_full_list(self):
        self.assertEqual(self._codes(self._records(search='toton')), ['ADV003'])

    def test_a_first_letter_typo_is_caught_by_the_fallback(self):
        # soundex keys on the first letter, so only the trigram pass can find this.
        self.assertEqual(self._codes(self._records(search='Rutan', page=1)), ['ADV003'])


class LedgerSearchTests(_SearchFixture):

    def test_payments_page_and_search(self):
        self._pay(['ADV001'], {'ADV001': '8500'})
        self._pay(['ADV003'])
        data = self._get(f'{BASE}/{self.run.pk}/payments/?page=1&page_size=1')
        self.assertEqual(data['count'], 2)
        self.assertEqual(len(data['results']), 1)
        found = self._get(f'{BASE}/{self.run.pk}/payments/?search=toton')
        self.assertEqual([row['employee_id'] for row in found['results']],
                         [self.no_account.pk])

    def test_holds_page_and_search(self):
        self.client.post(f'{BASE}/{self.run.pk}/hold/',
                         {'employee_ids': ['ADV002', 'ADV003'], 'reason': 'Clearance'},
                         format='json')
        paged = self._get(f'{BASE}/holds/?run_id={self.run.pk}&page=1&page_size=1')
        self.assertEqual(paged['count'], 2)
        self.assertEqual(len(paged['results']), 1)
        found = self._get(f'{BASE}/holds/?run_id={self.run.pk}&search=toton')
        self.assertEqual([h['employee_id'] for h in found], [self.no_account.pk])


class RunSearchTests(_SearchFixture):

    def setUp(self):
        super().setUp()
        self.run.location.add(self.head_office)

    def _ids(self, url):
        return [row['id'] for row in self._get(url)['results']]

    def test_the_queue_finds_a_misspelt_run_name(self):
        url = f'{BASE}/runs/?company_id={self.company.pk}&search=regulr'
        self.assertEqual(self._ids(url), [self.run.pk])

    def test_the_queue_summary_follows_the_search(self):
        found = self._get(f'{BASE}/summary/?company_id={self.company.pk}&search=june')
        missed = self._get(f'{BASE}/summary/?company_id={self.company.pk}&search=december')
        self.assertEqual((found['run_count'], missed['run_count']), (1, 0))

    def test_the_run_list_searches_fuzzily(self):
        url = (f'/api/service_payroll/payroll-runs/fetch/'
               f'?company_id={self.company.pk}&search=regulr%20june')
        self.assertEqual(self._ids(url), [self.run.pk])
        strip = self._get(f'/api/service_payroll/payroll-runs/status-summary/'
                          f'?company_id={self.company.pk}&search=december')
        self.assertEqual(strip['total_count'], 0)


class PayrollRecordPageTests(_SearchFixture):
    """The Payroll Record page pages runs and records; the old callers are untouched."""

    def test_runs_page_when_asked_and_list_otherwise(self):
        base = f'/api/service_payroll/payroll-runs/fetch-all/?company_id={self.company.pk}'
        self.assertIsInstance(self._get(base), list)
        paged = self._get(f'{base}&page=1&search=regulr')
        self.assertEqual([row['id'] for row in paged['results']], [self.run.pk])

    def test_records_page_and_search_when_asked_and_list_otherwise(self):
        base = f'/api/service_payroll/payroll-records/fetch-all/?payroll_run_id={self.run.pk}'
        self.assertEqual(len(self._get(base)), 4)
        paged = self._get(f'{base}&page=1&page_size=2')
        self.assertEqual((paged['count'], len(paged['results'])), (4, 2))
        found = self._get(f'{base}&page=1&search=toton')
        self.assertEqual(len(found['results']), 1)


class RecordBankDetailsTests(_SearchFixture):
    """Each row says which bank the salary goes to — or nothing, never a guess."""

    def _rows(self):
        return {row['employee_id']: row for row in self._records(state='all')['results']}

    def test_the_payroll_payment_method_names_the_bank(self):
        row = self._rows()['ADV001']
        self.assertEqual((row['bank_name'], row['branch_name'], row['account_number']),
                         ('Trust Bank Ltd', 'Gulshan', '0021021000123456'))

    def test_no_account_anywhere_is_blank(self):
        row = self._rows()['ADV003']
        self.assertEqual((row['bank_name'], row['account_number']), ('', ''))

    def test_the_profile_fills_the_gap(self):
        from employee.models import EmployeeBankInformation
        EmployeeBankInformation.objects.create(
            employee_id=self.no_account, bank_name='City Bank', branch_name='Mirpur',
            account_number=' 1122334455 ')
        row = self._rows()['ADV003']
        self.assertEqual((row['bank_name'], row['account_number']), ('City Bank', '1122334455'))
