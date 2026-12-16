import json
import platform

import psutil

print(
    json.dumps(
        {
            "os": platform.system(),
            "os_version": platform.release(),
            "architecture": platform.machine(),
            "processor": platform.processor(),
            "physical_cores": psutil.cpu_count(logical=False),
            "logical_cores": psutil.cpu_count(logical=True),
            "ram_gb": round(psutil.virtual_memory().total / 1e9, 2),
            "python_version": platform.python_version(),
        },
        indent=2,
    )
)
