"""
BengaliTextHandler.segment_mixed_text must always finish.

On 2026-12-22 an English run that began with a Bijoy pair ("Av", "ev", "iv"...) left the
loop index where it was, so the request spun forever and its debug print filled the disk.
Each case here runs in a worker thread with a deadline, so a regression fails instead of hanging.
"""
import threading

from django.test import SimpleTestCase

from core_hr.utils.text_handler import BengaliTextHandler

DEADLINE_SECONDS = 2


def run_with_deadline(func, *args):
    result = {}

    def target():
        result['value'] = func(*args)

    worker = threading.Thread(target=target, daemon=True)
    worker.start()
    worker.join(DEADLINE_SECONDS)
    if worker.is_alive():
        raise AssertionError(f'{func.__name__}{args!r} did not finish in {DEADLINE_SECONDS}s')
    return result['value']


class SegmentMixedTextTerminatesTests(SimpleTestCase):
    CASES = [
        'Avwg evsjv wjLwQ',
        'Private Level Driver',
        'Avwg writing evsjv text',
        'আমি বাংলা লিখছি',
        'I am writing English',
        'আমি writing evsjv',
        'ev',
        'iv mv nv',
        'Av',
        '   ',
        '123 Avwg',
        'A',
    ]

    def test_every_case_finishes_and_covers_the_input(self):
        for text in self.CASES:
            with self.subTest(text=text):
                segments = run_with_deadline(BengaliTextHandler.segment_mixed_text, text)
                self.assertTrue(segments)
                for segment in segments:
                    self.assertLessEqual(segment['start'], segment['end'])

    def test_bijoy_sentence_converts_to_unicode(self):
        result = run_with_deadline(BengaliTextHandler.convert_mixed_text_to_unicode, 'Avwg evsjv wjLwQ')
        self.assertRegex(result['converted_text'], r'[ঀ-৿]')

    def test_normalize_text_for_storage_finishes(self):
        for text in self.CASES:
            with self.subTest(text=text):
                run_with_deadline(BengaliTextHandler.normalize_text_for_storage, text)

    def test_empty_text(self):
        self.assertEqual(BengaliTextHandler.segment_mixed_text('')[0]['text'], '')
