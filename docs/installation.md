# Installation and removal

## Install through HACS

1. Open HACS and select **Custom repositories** from its menu.
2. Enter `https://github.com/maniaba/tuya-local-extended` and select **Integration**.
3. Choose **Download** for a first installation or **Redownload** if the repository is already installed. Under **Need a different version?**, select **v0.1.0-alpha.4**.
4. Restart Home Assistant and add **Tuya Local Extended** from **Settings → Devices & services**. [HACS custom repositories](https://www.hacs.xyz/docs/faq/custom_repositories/).

See the [compatibility matrix](compatibility.md) before updating Tuya Local on a system where both are installed.

## Manual installation

Use `tuya-local-extended-0.1.0-alpha.4.zip` from the release, or obtain the identical directory from a release checkout. Extract the archive so that **/config/custom_components/tuya_local_extended/manifest.json** exists. If Tuya Local is already installed, the two folders are siblings. Restart Home Assistant to load the manifest and install the TinyTuya requirement.

## Transfer an existing device

1. Back up Home Assistant and record the old sensor entity IDs, dashboard placements and automations.
2. Disable the sensor's own Tuya Local config entry under **Settings → Devices & services**. Wait for it to unload. Keep the entries for other devices enabled.
3. Add **Tuya Local Extended** and select **Transfer existing Tuya Local device**. Choose the disabled entry, verify the connection fields and select an appropriate mapping. Gateway children are outside this alpha's scope. For a Tuya Local entry set to automatic protocol selection, choose the actual version during migration.
4. Review the companion entity IDs and update the relevant automations and dashboards. You can rename companion entity IDs through Home Assistant if the desired IDs are free. Home Assistant initially reserves the original entity IDs in the upstream registry even when their entry is disabled.

## Disable or remove

Disable **Enable local communication** in the companion's options to pause its probes and mark the measurements unavailable. Home Assistant's **Disable** action unloads the entire companion entry. Wait for unload before re-enabling the corresponding Tuya Local entry. When both integrations reserve the same ID, the companion pauses and raises a repair issue.

Removing a companion entry through Home Assistant also removes its measurement cache. Remove all companion entries before uninstalling through HACS or removing only the `tuya_local_extended` directory, then restart. You may keep your own YAML profiles and the original Tuya Local installation.
