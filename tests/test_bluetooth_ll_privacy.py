"""Bluetooth LE on Marlin3 (patch 0036, FINDINGS 243): with the controller's address resolution on, the Marlin3
firmware reported a peer advertising with a private address as 00:00:00:00:00:00, so a connection through the
accept list never started. Patch 0036 clears LL Privacy from these controllers' LE features, for every mainline
series, and touches nothing else. Such a controller needs mainline's 397464709a20 too (scan unfiltered for host-resolved
peers), which 6.18.67 and 7.3.10 have."""
import unittest
from pathlib import Path

TOP = Path(__file__).resolve().parent.parent
PATCH = TOP / 'upstream/patches/0036-bluetooth-marlin3-host-address-resolution.patch'


class MarlinHostAddressResolution(unittest.TestCase):
    def test_ll_privacy_cleared_for_spreadtrum_only(self):
        p = PATCH.read_text()
        self.assertIn('+++ b/net/bluetooth/hci_event.c\n', p)
        hunk = p.split('+++ b/net/bluetooth/hci_event.c\n', 1)[1]
        self.assertIn('\n \tmemcpy(hdev->le_features, rp->features, 8);\n', hunk)
        self.assertIn('\n+\tif (hdev->manufacturer == 0x01ec)\n+\t\thdev->le_features[0] &= ~HCI_LE_LL_PRIVACY;\n', hunk)

    def test_only_hci_event_is_changed(self):
        files = [l for l in PATCH.read_text().splitlines() if l.startswith('+++ ')]
        self.assertEqual(['+++ b/net/bluetooth/hci_event.c'], files)

    def test_one_patch_with_its_number_for_every_series(self):
        # in patches/ itself, not in a series directory: 6.18 and 7.3 both get it
        names = [q.relative_to(TOP / 'upstream/patches').as_posix()
                 for q in (TOP / 'upstream/patches').rglob('0036-*.patch')]
        self.assertEqual([PATCH.name], names)


if __name__ == '__main__':
    unittest.main()
