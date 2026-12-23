import unittest
import train_alerts as ta


class StatusLayoutTests(unittest.TestCase):
    def test_each_direction_on_its_own_line(self):
        status = {"name": "c2c", "summary": "Good Service", "reasons": [],
                  "live": "WCF to BKG: 11:22 on time, 11:38 on time. BKG to WCF: 11:33 on time."}
        lines = ta.status_lines(status).split("\n")
        self.assertEqual(lines[0], "c2c: Good Service.")
        self.assertEqual(lines[1], "WCF to BKG:")
        self.assertTrue(lines[2].startswith("11:22 on time"))
        self.assertEqual(lines[3], "BKG to WCF:")
        self.assertEqual(lines[4], "11:33 on time.")

    def test_name_before_answers(self):
        self.assertEqual(ta.with_name("c2c: Good Service."), "Traincliff:\nc2c: Good Service.")
        self.assertEqual(ta.with_name("Sorry."), "Traincliff: Sorry.")


if __name__ == "__main__":
    unittest.main()
