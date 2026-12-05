"""Tests for `item.create_item_kggk`, the Item push to the site in Data Migration in KGGK's To Site.

On kggk-prod that site is gkexport. For an image field kggk-prod had no file for, the push sent
None, and gkexport saved it over its own image: Items there lost their images on 2026-12-03/04
(NE00469-001 among them). An empty image is now left out of the push; everything else is sent
as before.
"""

import unittest
from unittest.mock import MagicMock, patch

import frappe

from . import item

ITEM = "gke_customization.gke_order_forms.doc_events.item"
TO_SITE = "https://gk.example.invalid"
SETTINGS = {
    "from_site": "https://kg.example.invalid",
    "to_site": TO_SITE,
    "api_key": "key",
}

# What sync_attached_file_to_remote gives back: the target's URL, or None when this site has no
# readable file (blank field, or a File record that is missing here).
UPLOADED = {
    "/files/front.jpg": f"{TO_SITE}/files/front.jpg",
    "https://s3.example.invalid/cat.jpg": "https://s3.example.invalid/cat.jpg",
    "/files/missing.jpg": None,
}


def _item(**fields):
    doc = frappe._dict(
        doctype="Item",
        name="NE00469-001",
        item_code="NE00469-001",
        item_name="Necklace",
        setting_type="Nova Glow",
        old_tag_no="KXF15015",
        approx_gold=22.464,
        attributes=[],
    )
    doc.update(fields)
    return doc


def _response(status):
    response = MagicMock()
    response.status_code = status
    response.text = "{}"
    return response


class TestItemPushLeavesOutEmptyImages(unittest.TestCase):
    def setUp(self):
        self._patch(
            "frappe.db.get_single_value",
            side_effect=lambda doctype, field: SETTINGS.get(field),
        )
        self._patch(
            "frappe.get_single",
            return_value=frappe._dict(get_password=lambda *a, **k: "secret"),
        )
        self._patch("frappe.get_all", return_value=[])
        self._patch("frappe.logger")
        self._patch("frappe.log_error")
        self._patch(
            f"{ITEM}.sync_attached_file_to_remote",
            side_effect=lambda url, *a: UPLOADED.get(url),
        )
        self.put = self._patch("requests.put", return_value=_response(200))
        self.post = self._patch("requests.post", return_value=_response(200))

    def _patch(self, target, **kwargs):
        patcher = patch(target, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def sent(self, mock):
        mock.assert_called_once()
        return mock.call_args.kwargs["json"]

    def test_blank_images_are_not_sent(self):
        item.create_item_kggk(_item())
        body = self.sent(self.put)
        for fieldname in item.ITEM_IMAGE_FIELDS:
            self.assertNotIn(fieldname, body)
        # The rest of the push is unchanged.
        self.assertEqual(body["old_tag_no"], "KXF15015")
        self.assertEqual(body["approx_gold"], 22.464)

    def test_unreadable_file_is_not_sent_as_empty(self):
        """NE00469-001's image was set on kggk-prod but its file could not be read there."""
        item.create_item_kggk(_item(image="/files/missing.jpg"))
        self.assertNotIn("image", self.sent(self.put))

    def test_real_images_are_sent(self):
        item.create_item_kggk(
            _item(
                front_view="/files/front.jpg",
                custom_catalogue_image="https://s3.example.invalid/cat.jpg",
            )
        )
        body = self.sent(self.put)
        self.assertEqual(body["front_view"], f"{TO_SITE}/files/front.jpg")
        self.assertEqual(
            body["custom_catalogue_image"], "https://s3.example.invalid/cat.jpg"
        )
        self.assertNotIn("top_view", body)

    def test_create_on_404_also_leaves_out_empty_images(self):
        self.put.return_value = _response(404)
        item.create_item_kggk(_item(front_view="/files/front.jpg"))
        body = self.sent(self.post)
        self.assertEqual(body["front_view"], f"{TO_SITE}/files/front.jpg")
        for fieldname in set(item.ITEM_IMAGE_FIELDS) - {"front_view"}:
            self.assertNotIn(fieldname, body)

    def test_non_nova_glow_item_is_still_not_pushed(self):
        item.create_item_kggk(_item(setting_type="Open"))
        self.put.assert_not_called()
        self.post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
