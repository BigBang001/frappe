import frappe
from frappe.api.v2 import run_doc_method as run_doc_method_v2
from frappe.core.doctype.doctype.test_doctype import new_doctype
from frappe.handler import run_doc_method
from frappe.tests import IntegrationTestCase


def approved_only(doc, ptype=None, user=None, debug=False):
	return ptype == "read" or bool(doc.approved)


class TestRunDocMethodPermission(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.doctype = (
			new_doctype(
				is_submittable=1,
				allow_rename=1,
				fields=[{"label": "Approved", "fieldname": "approved", "fieldtype": "Check"}],
				permissions=[{"role": "Desk User", "read": 1, "write": 1, "submit": 1, "cancel": 1}],
			)
			.insert()
			.name
		)
		cls.approval_hooks = {
			"has_permission": {cls.doctype: ["frappe.tests.test_run_doc_method_permission.approved_only"]}
		}

	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")

		self.author = self.make_user()
		self.reader = self.make_user()

		frappe.set_user(self.author.name)
		self.private_note = self.make_note(public=0)
		self.public_note = self.make_note(public=1)
		frappe.set_user(self.reader.name)

		previous_request = getattr(frappe.local, "request", None)

		def restore_request():
			if previous_request is None:
				if hasattr(frappe.local, "request"):
					delattr(frappe.local, "request")
			else:
				frappe.local.request = previous_request

		self.addCleanup(restore_request)
		frappe.local.request = frappe._dict(method="POST")

	def make_user(self):
		user = frappe.get_doc(
			{
				"doctype": "User",
				"email": f"{frappe.generate_hash()}@example.com",
				"first_name": "Note",
				"send_welcome_email": 0,
				"roles": [{"role": "Desk User"}],
			}
		).insert(ignore_permissions=True)
		self.addCleanup(lambda: frappe.delete_doc("User", user.name, force=True, ignore_permissions=True))
		return user

	def make_note(self, public):
		note = frappe.get_doc({"doctype": "Note", "title": frappe.generate_hash(), "public": public}).insert(
			ignore_permissions=True
		)
		self.addCleanup(lambda: frappe.delete_doc("Note", note.name, force=True, ignore_permissions=True))
		return note

	def forged(self, note):
		return {
			"doctype": "Note",
			"name": note.name,
			"owner": self.reader.name,
			"modified": str(note.modified),
		}

	def forged_approval(self):
		record = frappe.get_doc({"doctype": self.doctype}).insert(ignore_permissions=True)
		return {**record.as_dict(), "approved": 1}

	def test_v2_checks_write_against_stored_row(self):
		self.assertRaises(
			frappe.PermissionError, run_doc_method_v2, "discard", self.forged(self.private_note)
		)

	def test_handler_checks_read_against_stored_row(self):
		self.assertRaises(
			frappe.PermissionError, run_doc_method, "discard", docs=self.forged(self.private_note)
		)

	def test_discard_checks_write_against_stored_row(self):
		self.assertRaises(
			frappe.PermissionError, run_doc_method, "discard", docs=self.forged(self.public_note)
		)

	def test_submit_checks_permission_against_stored_row(self):
		with self.patch_hooks(self.approval_hooks):
			self.assertRaises(frappe.PermissionError, run_doc_method, "submit", docs=self.forged_approval())

	def test_rename_checks_write_against_stored_row(self):
		with self.patch_hooks(self.approval_hooks):
			self.assertRaises(
				frappe.PermissionError,
				run_doc_method,
				"rename",
				docs=self.forged_approval(),
				args={"name": frappe.generate_hash()},
			)


@frappe.whitelist()
def get_title_for_test(self):
	return self.title


class TestRunDocMethodOnSubmittedDocument(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		if not frappe.db.exists("Role", "Submitted Doc Reader"):
			frappe.get_doc(
				{"doctype": "Role", "role_name": "Submitted Doc Reader", "desk_access": 1}
			).insert()
		cls.doctype = (
			new_doctype(
				is_submittable=1,
				fields=[{"label": "Title", "fieldname": "title", "fieldtype": "Data", "allow_on_submit": 1}],
				permissions=[
					{
						"role": "System Manager",
						"read": 1,
						"write": 1,
						"create": 1,
						"submit": 1,
						"cancel": 1,
					},
					{"role": "Submitted Doc Reader", "read": 1},
				],
			)
			.insert()
			.name
		)
		from frappe.model.document import Document

		Document.get_title_for_test = get_title_for_test
		cls.addClassCleanup(delattr, Document, "get_title_for_test")

	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		self.reader = self.make_user("Submitted Doc Reader")
		self.submitter = self.make_user("System Manager")

		frappe.set_user(self.submitter.name)
		self.record = frappe.get_doc({"doctype": self.doctype, "title": "stored"}).insert()
		self.record.submit()

		previous_request = getattr(frappe.local, "request", None)
		previous_response = frappe.local.response
		self.addCleanup(setattr, frappe.local, "response", previous_response)
		if previous_request is None:
			self.addCleanup(lambda: hasattr(frappe.local, "request") and delattr(frappe.local, "request"))
		else:
			self.addCleanup(setattr, frappe.local, "request", previous_request)
		frappe.local.request = frappe._dict(method="POST")
		frappe.local.response = frappe._dict(docs=[])

	def make_user(self, role):
		user = frappe.get_doc(
			{
				"doctype": "User",
				"email": f"{frappe.generate_hash()}@example.com",
				"first_name": "Submitted Doc",
				"send_welcome_email": 0,
				"roles": [{"role": role}],
			}
		).insert(ignore_permissions=True)
		self.addCleanup(lambda: frappe.delete_doc("User", user.name, force=True, ignore_permissions=True))
		return user

	def run_as(self, user, values=None):
		frappe.set_user(user.name)
		docs = {**self.record.as_dict(), **(values or {})}
		run_doc_method("get_title_for_test", docs=frappe.as_json(docs))
		return frappe.local.response.get("message")

	def test_reader_can_run_method_on_submitted_document(self):
		self.assertEqual(self.run_as(self.reader), "stored")

	def test_reader_values_are_not_applied_to_submitted_document(self):
		self.assertEqual(self.run_as(self.reader, {"title": "sent by reader"}), "stored")

	def test_submitter_values_are_still_applied(self):
		self.assertEqual(self.run_as(self.submitter, {"title": "sent by submitter"}), "sent by submitter")

	def test_submitter_still_gets_modified_check(self):
		self.assertRaises(
			frappe.TimestampMismatchError,
			self.run_as,
			self.submitter,
			{"modified": "2000-01-01 00:00:00"},
		)

	def test_v2_get_lets_reader_run_method_on_submitted_document(self):
		frappe.set_user(self.reader.name)
		frappe.local.request = frappe._dict(method="GET")
		document = {**self.record.as_dict(), "title": "sent by reader"}
		self.assertEqual(run_doc_method_v2("get_title_for_test", document), "stored")
