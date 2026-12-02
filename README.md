# HDRI Studio

**Browse your HDRI library, light the scene, and compose the camera background from one Blender sidebar.**

[Download HDRI Studio 1.0.5](https://github.com/clonegitroot/hdri-studio/releases/download/v1.0.5/hdri_studio_v1.0.5.zip) · [User guide (PDF)](HDRI_Studio_v1.0.5_README.pdf) · [License](LICENSE)

![HDRI Studio in Blender with the environment controls and Cycles ground settings open](docs/screenshots/blender-sidebar.png)

## Install

1. Download the [add-on ZIP](https://github.com/clonegitroot/hdri-studio/releases/download/v1.0.5/hdri_studio_v1.0.5.zip).
2. In Blender, open **Edit → Preferences → Add-ons** and choose **Install from Disk**. In older Blender 4.x versions, use **Install**.
3. Select the ZIP, enable **HDRI Studio**, then press **N** in the 3D Viewport and open the **HDRI Studio** tab.

The add-on targets Blender 4.0 and newer. Ground projection requires Cycles. Use your own `.hdr`, `.exr`, or `.pic` files.

## Light a scene

- **Browse your library.** Choose a folder and click **Scan Folder**. Enable **Recursive** to include subfolders. Pick an HDRI from the thumbnail grid or use **Previous**, **Next**, and **Random**. Use **+** to save frequently used folders.
- **Shape the light.** Adjust rotation, strength, gamma, saturation, and tint. Projection can be detected automatically or set to equirectangular or mirror ball. Use **Alt + Shift + R** and move the mouse horizontally to rotate the environment in the viewport.
- **Compose the background.** Show the lighting HDRI, a separate image, or a solid color behind the scene. The camera background has its own strength control.
- **Add a directional light.** Enable **Use Additional Sun** and click **Align Sun to HDRI** to estimate its direction and color from the brightest region of the panorama.

## Ground projection in Cycles

![Three material spheres on an HDRI-projected ground with soft contact shadows](docs/screenshots/cycles-ground.png)

*Cycles demo lit by a procedural HDRI, with ground projection enabled.*

Switch the renderer to **Cycles**, choose **HDRI** or **Separate Image** as the camera background, then enable **Ground Projection**. Start with a capture height of **1.6 m**, a dome radius of **25 m**, and a bevel of **2 m**. Match the capture height and ground level to your scene, and keep the camera inside the dome. Use **Ground Brightness** to trim the exposure of the shadow-receiving floor.

## License

The add-on source is available under the [GNU General Public License v3.0 or later](LICENSE).
