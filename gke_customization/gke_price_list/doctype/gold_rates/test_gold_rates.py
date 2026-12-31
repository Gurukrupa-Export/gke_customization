# Copyright (c) 2026, Gurukrupa Export and Contributors
# See license.txt

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from gke_customization.gke_price_list.doctype.gold_rates import gold_rates
from gke_customization.gke_price_list.doctype.gold_rates.gold_rates import GoldRates

# (dealer, method, row, dealer response, expected rate per 10 gram)
DEALERS = (
	(
		"Jain Jewels",
		"set_gold_value",
		0,
		"4972\tGOLD 999 WITH TDS READY\t-\t128633\t129500\t127683",
		128633,
	),
	(
		"J K Sons",
		"get_gold_value_1",
		1,
		"4903\tGLD 999 IMP AMD T+1\t128605\t128605\t129470\t127615",
		128605,
	),
	(
		"Arihant",
		"set_gold_rate_2",
		2,
		"4801\tGOLD 999 WITH GST\t128500\t128600\t129400\t127600",
		128600,
	),
	# The next three quote per gram.
	(
		"Mohanlal",
		"get_gold_rate_3",
		3,
		"1\tGOLD (PURE) INCL OF GST & TDS\t-\t-\t12860\t12950",
		128600,
	),
	(
		"Shiv Sahai",
		"get_gold_rate_4",
		5,
		'1\t"GLD CHN PURE"\t-\t-\t12860\t12950',
		128600,
	),
	(
		"SLN Bullion",
		"set_gold_rate_5",
		6,
		"1\tGOLD VJA IMP (999) T+1\t-\t12860\t12950",
		128600,
	),
)

TIME_COLUMNS = {9: "9_am", 15: "3_pm", 23: "11_pm"}


class TestGoldRatesUnit(unittest.TestCase):
	"""Every dealer rate is stored per 10 gram, in the live and in the time columns.

	Subcontracting Settings has one Gold Rate Unit for all days. A branch that stored the
	rate per gram made customer gold receipts ten times wrong.
	"""

	def _fetch(self, method, response_text, hour):
		rows = [{} for _ in range(7)]
		table = [SimpleNamespace(set=row.__setitem__) for row in rows]
		response = MagicMock(text=response_text)
		with (
			patch.object(gold_rates, "requests") as requests,
			patch.object(gold_rates, "datetime") as clock,
		):
			requests.get.return_value = requests.post.return_value = response
			clock.now.return_value.hour = hour
			getattr(GoldRates, method)(SimpleNamespace(table_djrm=table))
		return rows

	def test_rates_are_stored_per_10_gram(self):
		for dealer, method, index, response_text, expected in DEALERS:
			for hour, column in TIME_COLUMNS.items():
				with self.subTest(dealer=dealer, column=column):
					row = self._fetch(method, response_text, hour)[index]
					self.assertEqual(set(row), {"live_rate", column})
					self.assertAlmostEqual(row["live_rate"], expected)
					self.assertAlmostEqual(row[column], expected)
