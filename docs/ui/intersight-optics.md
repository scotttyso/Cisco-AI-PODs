## Optics Update

Cisco Field Notice [FN74435](https://www.cisco.com/c/en/us/support/docs/field-notices/744/fn74435.html) describes a
firmware defect in some 800G OSFP / OSFPR optical modules (OSFP-800G-DR8, OSFP-800G-DR8P, OSFPR-800G-DR8 and
OSFP-2X400G-FR4): after a trigger event such as a port shut / no shut, a loss of signal, or a link flap, the transmit
power stays off and the link stays down until the module is reset or its firmware is upgraded. This page mitigates it
on standalone UCS servers by booting them from the optics firmware ISO, which stages the fixed firmware by itself.

### What is performed

1. **Check servers** logs in to each selected CIMC over Redfish, reads the model, serial number, power state, and
   virtual media, and tests that the ISO downloads from this server. Nothing is changed.
2. **Mount ISO and boot** inserts the ISO as CIMC virtual media over HTTPS, sets a one-time boot from it, and
   restarts the server (a powered-off server is powered on). The ISO runs a wizard that checks every optic and updates
   the ones that need it without any interaction. Modules from other vendors, or already at the fixed version, are
   skipped.
3. **Eject ISO and clear boot override** removes the virtual media and clears the boot override once the wizard has
   finished.

### Steps

1. Upload the firmware ISO on the **File Server** page and select it under **Firmware ISO**. The address the servers
   use to download it defaults to this server's `/os-images` address; change it if the servers reach this server on a
   different address.
2. Under **Servers**, leave selected the servers that still need the update and unselect the ones already mitigated.
   The list is the standalone servers on **Claim Targets**; store the CIMC password under **Passwords and secrets**.
3. Run **Check servers** and fix anything it reports (the ISO must answer with HTTP 200 and the CIMC must log in).
4. Run **Mount ISO and boot**. The servers restart, so use servers that are not running workloads.
5. To watch a server, choose **Open CIMC** in its row and launch the vKVM. The wizard prints a summary for every
   optic and ends with **All modules requiring an update activated successfully**. Without a key press the server
   restarts after 180 seconds.
6. Select the finished servers and choose **Mark selected complete**, then run **Eject ISO and clear boot override**.

### Guidelines

- The ISO must be readable by the web server (mode `0644`, SELinux label `httpd_sys_content_t`). If a CIMC reports
  that it cannot mount the image, check the Nginx error log; a file moved in with `mv` keeps its old label.
- Only servers from Claim Targets with the UCS server role are listed. HGX / MGX nodes use their own BMC workflow.
- Run the **Check servers** action again after changing the selection, the ISO, or the address.
- A server that shows **Failed** keeps the ISO mounted only if the mount itself succeeded; run **Eject ISO and clear
  boot override** to clean it up before trying again.
