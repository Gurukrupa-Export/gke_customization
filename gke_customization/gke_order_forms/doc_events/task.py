import frappe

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
    """Run the core overdue task job on the long queue with a one hour timeout.
    The core daily job is stopped by a patch because the default queue timeout kills it.
    A run that is already queued or running is not queued a second time."""
    job = frappe.enqueue(
        "erpnext.projects.doctype.task.task.set_tasks_as_overdue",
        queue="long",
        job_id=TASK_OVERDUE_JOB_ID,
        deduplicate=True,
        timeout=3600,
    )
    if not job:
        frappe.logger("set_tasks_as_overdue").info(
            "Overdue task job not queued, a previous run is still queued or running"
        )
