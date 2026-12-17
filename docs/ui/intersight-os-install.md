## OS Installation

Installs Linux, VMware ESXi, or Windows on servers claimed in Intersight with the Intersight OS installation. The page
registers an operating system image from this server's File Server, prepares the installation file (a cloud-init,
kickstart, or unattended answer file), and starts and follows the install on each selected server.

### What is performed

1. **OS image** creates an Intersight *OS image link* that points at the ISO on the File Server. Intersight stores only
   the link; the server downloads the ISO from this address while it installs, so the servers being built must reach it.
2. **Installation file** is either an Intersight template or one of your own files. Intersight templates take the
   standard answers (host name, IP configuration, DNS servers, password). A file you save can use placeholders of your own
   (`{{ .HostName }}`, and `{{ .secure.Password }}` for a secret); Intersight rejects the `.answers.` placeholders of its
   templates in a saved file, so **Copy to my files** renames them for you.
3. **Server Configuration Utility** is the image the server boots into before the operating system is installed.
   Intersight's own images cover M6 and newer servers. For an older server (for example a B200 M5) or another version,
   upload the utility ISO to the File Server and register it here with its version and the server models it supports.
4. **Install** sends one install request per selected server: the image, the installation file, the utility image for
   the server model, the boot drive, and the values you entered. The state and progress of every install are shown on
   the page.

### Steps

1. Upload the OS image, and the Server Configuration Utility image if the server needs one that Intersight does not
   provide, on the **File Server** page.
2. Open **OS Installation**, store the Intersight API key, and **Connect**. Choose the **Organization**.
3. Choose the **Vendor** and **Version**, select the ISO, check the address the servers use, and **Register image link**.
4. If the server list shows **No utility image supports this model**, register a utility image under **Server
   Configuration Utility**.
5. Choose the installation file. To change a template, select it, choose **Copy to my files**, edit it, name it, and
   **Save my file**. Upload a file instead to use your own.
6. Select the servers (the list is the servers the organization can use; filter by model, management mode, or power).
   Enter the shared network values, then each server's host name and IP address. Confirm the boot drive and the utility
   image, and enter the root or administrator password.
7. Select the image link in the OS image table and choose **Install**. Confirm the warning: the boot drive is erased.

### Guidelines

- The password is hashed for Linux and ESXi and encoded for Windows before it is sent. It is not stored.
- The boot drive list comes from the virtual drives Intersight discovered on the server (for example the M.2 boot volume).
- A saved file's placeholders are listed under the editor. Names that are not host name, address, DNS, or the password
  appear as extra inputs.
- Saving or deleting an installation file or an image link changes the Intersight account for that organization.
