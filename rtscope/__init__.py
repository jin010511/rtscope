"""RTScope — close the loop between real-time analysis and QNX 8.0.

RTScope takes a task set, proves (or refutes) that it is schedulable under
fixed-priority preemption, generates a buildable QNX 8.0 project for it, and
compares the predicted worst-case response times with what the target actually
did.
"""

__version__ = "0.1.0"
__all__ = ["__version__"]
