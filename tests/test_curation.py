from unittest import TestCase
from scripts.curate_traces import pin


class Curation(TestCase):
    def test_protect_action_pairs_labels_and_transitions(self):
        events = []
        for n in range(20):
            events.append(
                dict(event="frame", sha256=str(n), frame=dict(session_id="s", frame_id=n))
            )
            events.append(dict(event="prediction", scene="WORLD" if n < 6 else "FIGHT"))
            if n == 12:
                events.append(dict(event="decision", command=dict(session_id="s", frame_id=n)))
                events.append(dict(event="receipt", frame_id=n))
        frames, protected = pin(events, {"8"})
        self.assertEqual(len(frames), 20)
        self.assertTrue({0, 1, 5, 6, 8, 11, 12, 13, 14, 18, 19} <= protected)
        self.assertNotIn(3, protected)
