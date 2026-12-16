Okay, so I've began laying the groundwork for a full switching network test via Houston (similar to the preset_switching_test midi controlled load sequence, with an exhaustive list of configurations on a group of presets called xxx, which I have began to make).

# Real World Setup
You are currently in a VSCodium window which is SSH'd to a Raspberry Pi CM5 inside a prototype Artemis. This is connected by several wires to a Behringer XR18 Headless Mixer, which in turn is connected by USB to my host machine (Pi500+).

## XR18 / Artemis Cable Configuration
Below are what each port on the artemis is actually plugged into at the moment on the mixer:

### Artemis Audio Output Connections
L1 Send = XR18 Input 2
L2 Send = XR18 Input 3
L3 Send = XR18 Input 4
L4 Send = XR18 Input 5
L5 Send = XR18 Input 6
Output 1 = XR18 Input 7
Output 2 = XR18 Input 8

### Artemis Audio Input Connections
Input 1 = XR18 Aux Output 1
L1 Return = XR18 Aux Output 2
L2 Return = XR18 Aux Output 3
L3 Return = XR18 Aux Output 4
L4 Return = XR18 Aux Output 5
L5 Return = XR18 Aux Output 6

### Artemis MIDI Input Connections
MIDI In = XR18 MIDI OUT

# Artemis Setup
In conjuntion with the real world wiring, the pedalboard currently set up and in use by Houston is just:
L1 = L1
L2 = L2
L3 = L3
L4 = L4
L5 = L5

Each of the loops being connected through the mixer means that we can correctly profile if houston / the firmware / the PCB is accurately reaching all possible relay states, without needing to be sending UART commands to the device.

# On-device presets
We now have (thanks to the new populate.py) 647 presets on-device, all addressed by Midi CC commands CC 1 1 0 through to CC 1 6 6 - each representing a unique relay state for the PCB inside the prototype.

# Your goal - why I need these
These will allow us to later develop the preset_switching_test folder to cover a test for every single permutation over the two buses - meaning that quality control for the PCB's (at least in terms of loop switching) can be done from a single test

My previous attempt at this was the /home/dev/artemis-os/src/artemis-fw/stm32cube/artemis-fw/tools/switcher_test folder - which defines an incomplete JACK tool for this purpose.

## The existing switcher test
The original plan for this is that each physical loop would map in QJACKCTL to a pitch shifting plugin - with each loop having a different shift value. The mixer could then be used to measure the relative pitch of each connected input (all loop sends) - which would give a unique pitch signature for each permutation of loops. This list of complete signatures could then be compared to a control list (generated once by doing the loop switching deterministically within JACK itself with the same pitch values rather than through Midi loaded presets).

The old implementation did not use Midi to load the presets, and actually shifted to a gain based model (which is easier to work with, and still should give unique signatures, so long as nothing peaks) - instead using raw ACP commands to test the switching. This was lacking: leaving the houston side implementation of the firmware completely unchecked, not to mention that the old check was entirely manual.

## Your new version
Taking the above (and its pointed to files) as context, please implement a new version of the JACK capable test plugin - including a runner to launch and configure the plugin; loading each preset in turn; and recording the signatures for each. Your new implementation should also include a mode for generating the comparison table, as well as evaluating any run against it once it is complete.

To be clear, your new test will be ran from this test computer NOT on the device itself (since it relies on the external X18 mixer to function for Midi loading), and once you're finished implementing, I'll be attempting to run a test on the device I'm currently ssh'd into.

Do not use any subagents in this pass.