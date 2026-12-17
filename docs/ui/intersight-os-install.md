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
   upload the utility ISO to the File Server and register it here. The list shows only files with scu in the name, and
   the version is read from the file name (ucs-scu-6.3.2c.iso is 6.3(2c)); choose the server models it supports.
   File lists are read each time you open them, so a file uploaded after the page opened appears.
   **Supported operating systems** reads the chosen utility ISO and lists, for a server model, the operating systems
   and versions it can install. The list is per model: an older utility image or an older server can lack an operating
   system that a newer model has (for example, ucs-scu-7.1.7 lists Rocky Linux for the X210c M6 but not for the B200 M5).
   Before an install starts, the page checks the OS image against that list and warns when the utility image of a
   server does not include it; Intersight otherwise fails the install about a quarter of the way in.
4. **Install** sends one install request per selected server: the image, the installation file, the utility image for
   the server model, the boot drive, and the values you entered. The state and progress of every install are shown on
   the page. The **KVM** column opens the console of each server (out-of-band and in-band addresses reported by
   Intersight, so it also works for blades) so the installer can be watched; sign in with a KVM or local user of the
   server. The status follows the Intersight workflow, and a failed install shows the reason Intersight gives.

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
   Answer the placeholders of the installation file either in **Input fields** or in **YAML**: shared values (netmask,
   gateway, DNS) go under common, and each server lists its host name, IP address, BootDrive (virtual drive id) and
   UtilityImage. YAML is the better choice for many servers or a repeatable build because it can be reviewed and pasted
   in one piece; both views edit the same values and you can switch at any time. Enter the root or administrator
   password in its field; it is never put in the YAML or saved. The **network interfaces** of the selected servers are
   listed above the server rows (read from Intersight: the host Ethernet interfaces and the vNICs of the assigned server
   profile); select one interface per server and its MAC address fills the server's network device.
7. Select the image link in the OS image table and choose **Install**. Confirm the warning: the boot drive is erased.

### Guidelines

- The password is hashed for Linux and ESXi and encoded for Windows before it is sent. It is not stored.
- The boot drive list comes from the virtual drives Intersight discovered on the server (for example the M.2 boot volume).
- A saved file's placeholders are listed under the editor. Names that are not host name, address, DNS, or the password
  appear as extra inputs.
- Saving or deleting an installation file or an image link changes the Intersight account for that organization.
