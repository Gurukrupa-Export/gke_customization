
"""Signed access to the private CloudFront distribution for portal photos.
 
site_config.json keys (set at deploy, never commit the private key):
  cloudfront_domain       e.g. "https://d1m7jnyva020w4.cloudfront.net"
  cloudfront_key_pair_id  e.g. "K3NWB20SWVYJHO"
  cloudfront_private_key  the PEM text of the private key for that key pair
    (or cloudfront_private_key_path: absolute path to the .pem file)
"""
 
import base64
import json
import time
 
import frappe
from frappe import _
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
 
ACCESS_WINDOW_SEC = 12 * 60 * 60
 
 
def _cf_b64(data: bytes) -> str:
	"""Base64 in the URL-safe form CloudFront expects."""
	return base64.b64encode(data).decode().replace("+", "-").replace("=", "_").replace("/", "~")
 
 
def _private_key():
	pem = frappe.conf.get("cloudfront_private_key")
	if not pem and frappe.conf.get("cloudfront_private_key_path"):
		with open(frappe.conf.get("cloudfront_private_key_path"), "rb") as f:
			pem = f.read().decode()
	if not pem:
		return None
	return serialization.load_pem_private_key(pem.replace("\\n", "\n").encode(), password=None)
 
 
@frappe.whitelist()
def get_image_access():
	"""One signature for every portal photo on the CloudFront domain, valid for 12 hours."""
	if frappe.session.user == "Guest":
		frappe.throw(_("Please log in to view images."), frappe.PermissionError)
 
	domain = (frappe.conf.get("cloudfront_domain") or "").rstrip("/")
	key_pair_id = frappe.conf.get("cloudfront_key_pair_id")
	key = _private_key()
	if not domain or not key_pair_id or key is None:
		frappe.throw(_("CloudFront image access is not configured on this site."))
 
	expires = int(time.time()) + ACCESS_WINDOW_SEC
	policy = json.dumps(
		{"Statement": [{"Resource": f"{domain}/*", "Condition": {"DateLessThan": {"AWS:EpochTime": expires}}}]},
		separators=(",", ":"),
	).encode()
	signature = key.sign(policy, padding.PKCS1v15(), hashes.SHA1())
 
	query = f"Policy={_cf_b64(policy)}&Signature={_cf_b64(signature)}&Key-Pair-Id={key_pair_id}"
	return {"query": query, "expires": expires, "domain": domain}