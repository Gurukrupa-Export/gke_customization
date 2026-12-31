import frappe
from frappe.utils import getdate, today
from rq.timeouts import JobTimeoutException

TASK_OVERDUE_JOB_ID = "set_tasks_as_overdue"


def has_permission(doc, ptype, user):
    if ptype != "read":
        return True

    if "Task Manager" in frappe.get_roles(user):
        return True

    if doc.owner == user:
        return True

    assigned = frappe.db.exists(
        "ToDo",
        {
            "reference_type": "Task",
            "reference_name": doc.name,
            "allocated_to": user,
        },
    )

    return bool(assigned)


def enqueue_set_tasks_as_overdue():
    """Run the overdue task job on the long queue with a one hour timeout.
    The core daily job is stopped by a patch because one failing task aborts its whole run.
    A run that is already queued or running is not queued a second time."""
    job = frappe.enqueue(
        "gke_customization.gke_order_forms.doc_events.task.set_tasks_as_overdue",
        queue="long",
        job_id=TASK_OVERDUE_JOB_ID,
        deduplicate=True,
        timeout=3600,
    )
    if not job:
        frappe.logger("set_tasks_as_overdue").info(
            "Overdue task job not queued, a previous run is still queued or running"
        )


def set_tasks_as_overdue():
    """Mark tasks past their expected end date as Overdue, like the core job, but one
    failing task does not stop the others. If the linked project no longer exists, the
    task is still marked and only the project update is skipped."""
    tasks = frappe.get_all(
        "Task",
        filters={
            "status": ["not in", ["Cancelled", "Completed", "Template", "Overdue"]],
            "exp_end_date": ["<", today()],
        },
        fields=["name", "status", "review_date", "project"],
    )
    existing_projects = set(frappe.get_all("Project", pluck="name"))

    for task in tasks:
        if (
            task.status == "Pending Review"
            and task.review_date
            and getdate(task.review_date) > getdate()
        ):
            continue

        try:
            task_doc = frappe.get_doc("Task", task.name)
            if task.project and task.project not in existing_projects:
                # Makes the core update_project skip the missing project.
                task_doc.flags.from_project = True
            task_doc.update_status()
            # Background job: keep finished tasks if a later one fails or the job times out.
            frappe.db.commit()
        except JobTimeoutException:
            raise
        except Exception:
            frappe.db.rollback()
            frappe.log_error(
                title="Set Task as Overdue Failed",
                reference_doctype="Task",
                reference_name=task.name,
            )
            frappe.db.commit()
