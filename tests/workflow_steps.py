"""The steps of a workflow's job, for the tests that read the workflows.

GitHub runs the steps of a `parallel` group at the same time. They are nested one
level down in the file, and what a test asks of a job (its caches, its commands)
is asked of them too."""


def flat_steps(job) -> list:
    """Every step of *job*, those of a `parallel` group in their place."""
    return [step for entry in job.get("steps") or [] for step in entry.get("parallel", [entry])]
