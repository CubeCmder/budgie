from dataclasses import FrozenInstanceError
from datetime import datetime
from decimal import Decimal
from unittest import TestCase

from budgie.readers.parsed import ColumnMapping, MappingError, ParsedTransaction, RowError, RowShapeError

CASES = [
    [['Date', 'Description', 'Amount'], ['10-10-2026', 'Hello', '10'], {'amount': '10', 'date': '10-10-2026', 'description': 'Hello', 'ext_id': '', 'merchant': '', 'notes': ''}]
         ]

DUPLICATE_HEADERS = ['Date', 'Description', 'Amount', 'Date']

class TestColumnMapping(TestCase):
    """Column mapping data extracted from one CSV row."""

    def _basic_mapping(self):
        return ColumnMapping(date='Date',
                             description='Description',
                             amount='Amount')

    def test_column_mapping_resolver(self):
        mapping = self._basic_mapping()
        for case in CASES:
            header, data, expected = case
            with self.subTest(header=header, data=data, expected=expected):

                solver = mapping.resolver(header)
                res = solver(data)

                self.assertEqual(res, expected)

    def test_duplicate_headers_raises_error(self):
        mapping = self._basic_mapping()
        with self.assertRaises(ValueError):
            mapping.resolver(DUPLICATE_HEADERS)


class TestResolverMatching(TestCase):
    """A header is matched by meaning, not by exact bytes."""

    def mapping(self, **kw):
        return ColumnMapping(date='Date', description='Description', amount='Amount', **kw)

    def resolve(self, header, row, **kw):
        return self.mapping(**kw).resolver(header)(row)

    def test_case_is_ignored(self):
        got = self.resolve(['date', 'DESCRIPTION', 'aMoUnT'], ['2025-03-04', 'A', '1'])
        self.assertEqual({'date': '2025-03-04', 'description': 'A', 'amount': '1'}, {k: got[k] for k in ('date', 'description', 'amount')})

    def test_surrounding_and_repeated_whitespace_is_ignored(self):
        got = self.resolve(['  Date ', 'Description', '\tAmount\t'], ['2025-03-04', 'A', '1'])
        self.assertEqual('2025-03-04', got['date'])
        self.assertEqual('1', got['amount'])

        mapping = ColumnMapping(date='Posted Date', description='Description', amount='Amount')
        got = mapping.resolver(['Posted   Date', 'Description', 'Amount'])(['2025-03-04', 'A', '1'])
        self.assertEqual('2025-03-04', got['date'])

    def test_a_bom_on_the_first_header_cell_is_ignored(self):
        """Excel's UTF-8 files start with U+FEFF, which used to make the first column unfindable."""
        got = self.resolve(['\ufeffDate', 'Description', 'Amount'], ['2025-03-04', 'A', '1'])
        self.assertEqual('2025-03-04', got['date'])

    def test_the_mapped_name_is_normalised_too(self):
        mapping = ColumnMapping(date=' DATE', description='description ', amount='\ufeffAmount')
        got = mapping.resolver(['Date', 'Description', 'Amount'])(['2025-03-04', 'A', '1'])
        self.assertEqual(('2025-03-04', 'A', '1'), (got['date'], got['description'], got['amount']))

    def test_column_order_in_the_file_does_not_matter(self):
        got = self.resolve(['Amount', 'Extra', 'Description', 'Date'], ['9', 'x', 'D', '2025-03-04'])
        self.assertEqual(('2025-03-04', 'D', '9'), (got['date'], got['description'], got['amount']))

    def test_optional_columns_are_mapped_when_named(self):
        got = self.resolve(['Date', 'Description', 'Amount', 'Payee', 'Ref', 'Memo'],
                           ['2025-03-04', 'A', '1', 'Costco', 'R-1', 'note'],
                           merchant='payee', ext_id='REF', notes='memo')
        self.assertEqual(('Costco', 'R-1', 'note'), (got['merchant'], got['ext_id'], got['notes']))

    def test_unmapped_optional_columns_are_empty_strings(self):
        got = self.resolve(['Date', 'Description', 'Amount'], ['2025-03-04', 'A', '1'])
        self.assertEqual(('', '', ''), (got['merchant'], got['ext_id'], got['notes']))

    def test_unmapped_columns_may_repeat_or_be_blank(self):
        """Only the columns we read have to be unambiguous."""
        got = self.resolve(['Date', 'Description', 'Amount', '', '', 'Extra', 'Extra'], ['2025-03-04', 'A', '1', '', '', 'x', 'y'])
        self.assertEqual('2025-03-04', got['date'])

    def test_cells_beyond_the_mapped_ones_are_ignored(self):
        got = self.resolve(['Date', 'Description', 'Amount'], ['2025-03-04', 'A', '1', 'extra', 'cells'])
        self.assertEqual('1', got['amount'])


class TestResolverValidation(TestCase):
    """A mapping that does not fit the header must fail loudly, once, up front."""

    def mapping(self, **kw):
        return ColumnMapping(date='Date', description='Description', amount='Amount', **kw)

    def test_missing_required_column_raises_a_mapping_error(self):
        with self.assertRaises(MappingError):
            self.mapping().resolver(['Posted', 'Memo', 'Value'])

    def test_mapping_error_is_a_value_error(self):
        with self.assertRaises(ValueError):
            self.mapping().resolver(['Posted', 'Memo', 'Value'])

    def test_message_lists_every_problem_not_just_the_first(self):
        with self.assertRaises(MappingError) as context:
            self.mapping().resolver(['Posted', 'Memo', 'Value'])
        message = str(context.exception)
        for field in ('date', 'amount', 'description'):
            with self.subTest(field=field):
                self.assertIn(field, message)

    def test_message_lists_the_available_columns(self):
        with self.assertRaises(MappingError) as context:
            self.mapping().resolver(['Posted', 'Memo', 'Value'])
        message = str(context.exception)
        for column in ('Posted', 'Memo', 'Value'):
            with self.subTest(column=column):
                self.assertIn(column, message)

    def test_available_columns_are_shown_without_the_bom(self):
        with self.assertRaises(MappingError) as context:
            self.mapping().resolver(['\ufeffPosted', 'Memo', 'Value'])
        self.assertNotIn('\ufeff', str(context.exception))

    def test_a_typo_in_an_optional_column_is_an_error_not_silence(self):
        with self.assertRaises(MappingError) as context:
            self.mapping(merchant='Payeee').resolver(['Date', 'Description', 'Amount', 'Payee'])
        self.assertIn('Payeee', str(context.exception))

    def test_a_mapped_column_appearing_twice_is_ambiguous(self):
        with self.assertRaises(MappingError) as context:
            self.mapping().resolver(['Date', 'Description', 'Amount', 'date'])
        message = str(context.exception)
        self.assertIn('Date', message)
        self.assertIn('1, 4', message)  # the positions, so the user can find them

    def test_a_header_that_differs_only_by_case_counts_as_a_duplicate(self):
        with self.assertRaises(MappingError):
            self.mapping().resolver(['Date', 'DATE', 'Description', 'Amount'])

    def test_an_empty_header_fails_cleanly(self):
        with self.assertRaises(MappingError):
            self.mapping().resolver([])


class TestResolverRows(TestCase):
    """The function returned by resolver() applied to rows."""

    def solver(self, **kw):
        return ColumnMapping(date='Date', description='Description', amount='Amount', **kw).resolver(
            ['Date', 'Description', 'Amount', 'Ref'])

    def test_a_short_row_raises_row_shape_error_naming_the_column(self):
        with self.assertRaises(RowShapeError) as context:
            self.solver()(['2025-03-04', 'A'])
        message = str(context.exception)
        self.assertIn('Amount', message)
        self.assertIn('3', message)  # the position it should have been at

    def test_row_shape_error_is_a_value_error(self):
        with self.assertRaises(ValueError):
            self.solver()(['2025-03-04'])

    def test_a_row_short_only_in_unmapped_columns_is_fine(self):
        """Writers often drop trailing empty cells; that must not matter if we do not read them."""
        self.assertEqual('1', self.solver()(['2025-03-04', 'A', '1'])['amount'])

    def test_a_row_short_in_a_mapped_optional_column_raises(self):
        with self.assertRaises(RowShapeError):
            self.solver(ext_id='Ref')(['2025-03-04', 'A', '1'])

    def test_values_are_returned_untouched(self):
        got = self.solver()(['  2025-03-04 ', ' A  b ', ' 1 '])
        self.assertEqual(('  2025-03-04 ', ' A  b ', ' 1 '), (got['date'], got['description'], got['amount']))

    def test_the_solver_is_reusable_across_rows(self):
        solver = self.solver()
        self.assertEqual('1', solver(['d', 'a', '1'])['amount'])
        self.assertEqual('2', solver(['d', 'a', '2'])['amount'])

    def test_a_row_may_be_a_tuple(self):
        self.assertEqual('1', self.solver()(('d', 'a', '1'))['amount'])


class TestColumnMappingSettings(TestCase):
    """The per-account settings carried by the mapping."""

    def test_defaults_infer_everything(self):
        mapping = ColumnMapping(date='Date', description='Description', amount='Amount')
        self.assertEqual((None, None, None), (mapping.date_format, mapping.prefer_day_first, mapping.decimal_separator))

    def test_is_immutable_and_hashable_so_it_can_be_stored_per_account(self):
        mapping = ColumnMapping(date='Date', description='Description', amount='Amount', date_format='%d/%m/%Y')
        with self.assertRaises(FrozenInstanceError):
            mapping.date = 'Other'  # type: ignore[misc]
        self.assertEqual(mapping, ColumnMapping(date='Date', description='Description', amount='Amount', date_format='%d/%m/%Y'))
        self.assertEqual(1, len({mapping, ColumnMapping(date='Date', description='Description', amount='Amount', date_format='%d/%m/%Y')}))


class TestParsedTransaction(TestCase):
    def txn(self, **kw):
        base = dict(date=datetime(2025, 3, 4), amount=Decimal('-4.50'), description='COFFEE', merchant='', notes='', ext_id='', raw_row=['a'])
        return ParsedTransaction(**{**base, **kw})

    def test_is_immutable(self):
        with self.assertRaises(FrozenInstanceError):
            self.txn().amount = Decimal(1)  # type: ignore[misc]

    def test_carries_the_external_id(self):
        self.assertEqual('R-1', self.txn(ext_id='R-1').ext_id)

    def test_line_is_provenance_and_ignored_by_equality(self):
        self.assertEqual(self.txn(line=3), self.txn(line=99))
        self.assertEqual(3, self.txn(line=3).line)
        self.assertEqual(0, self.txn().line)

    def test_other_fields_take_part_in_equality(self):
        self.assertNotEqual(self.txn(), self.txn(amount=Decimal('-4.51')))
        self.assertNotEqual(self.txn(), self.txn(ext_id='R-1'))

    def test_positional_order_is_stable(self):
        txn = ParsedTransaction(datetime(2025, 3, 4), Decimal(1), 'D', 'M', 'N', 'E', ['x'])
        self.assertEqual(('D', 'M', 'N', 'E'), (txn.description, txn.merchant, txn.notes, txn.ext_id))


class TestRowError(TestCase):
    def test_text_includes_line_column_message_and_value(self):
        error = RowError(7, 'Amount', 'N/A', 'Cannot parse money')
        self.assertEqual("line 7, column 'Amount': Cannot parse money (value 'N/A')", str(error))

    def test_whole_row_problem_has_no_column_or_value(self):
        self.assertEqual('line 3: row is too short', str(RowError(3, None, '', 'row is too short')))
