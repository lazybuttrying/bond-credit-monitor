"""Issuer classification by name. Needs pandas, no trade files:
python3 test_industry.py"""
import unittest

from build_events import group_of
from build_issuers import industry_of


class Industry(unittest.TestCase):
    def test_oilbank_is_a_company(self):
        for name in ("에이치디현대오일뱅크", "현대오일뱅크"):
            self.assertEqual(industry_of(name), "일반기업")
            self.assertEqual(group_of(name, industry_of), "corp")

    def test_banks_stay_banks(self):
        for name in ("국민은행", "우리은행조건부자본증권", "아이엠뱅크",
                     "한국씨티은행", "카카오뱅크"):
            self.assertEqual(group_of(name, industry_of), "bank")

    def test_policy_banks_stay_apart(self):
        for name in ("중소기업은행", "산업금융채권", "한국수출입금융"):
            self.assertEqual(group_of(name, industry_of), "policy")


if __name__ == "__main__":
    unittest.main()
