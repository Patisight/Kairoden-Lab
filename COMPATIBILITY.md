# Compatibility Matrix / 版本兼容矩阵

**简体中文** | **English**

| Kairoden Lab | HFSS-Optimizer | Python | NumPy | PyAEDT (Optional) | Tested Scope | Status |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `v0.8.2.0-beta.4` | `v2.0.0-beta.4` | `3.11–3.13` | `>= 1.24` | `1.9.0` (probe only) | Offline preflight (`kairoden_beta_preflight.py`), MCP 10-tool discovery, detached async worker, blind-review scope isolation, update-channel isolation | Verified offline (real HFSS solve pending user approval) |
| `v0.8.2.0-beta.3` | `v2.0.0-beta.3` | `3.13` | `>= 1.24` | `1.9.0` (probe only) | Initial MCP proxy & mock runs | Superseded by `beta.4` |

## Interface Contract / 接口契约
- **Manifest**: `kairoden_plugin.json` (`id: "hfss-optimizer"`, `mcp_command: ["python", "-u", "mcp_plugin.py"]`).
- **Scope keys forwarded by Kairoden Lab**: `project_id`, `owner_member`, `task_id`, `room_type`.
- **Update policy**: Never mix `stable` and `beta` tags; parallel Beta vs. Stable instances must use distinct `KAIRODEN_HOME` and `--port`.
- **Real EM validation note**: Automated tests never launch Ansys HFSS or consume licenses; real `.aedt` solves must be executed manually on a copy (`copy_project_for_run=True`) with `data_source="real_hfss"` verified in `report.md`.
