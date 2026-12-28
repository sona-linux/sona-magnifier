Sona Magnifier

A screen magnifier for people with low vision. It works on its own,
with or without a screen reader. It can also read highlighted text aloud
with the voices of Speech Dispatcher.

WHAT IT DOES

- Full screen: the whole screen is magnified, and follows the pointer.
- Lens: a magnifying glass that moves with the pointer. Everything
  outside it stays as it is.
- Zoom from 1 to 32 times, in steps you choose (0.25, 0.5, 1 or 2).
- Colors: invert colors, grayscale, and high contrast schemes: black on
  white, white on black, yellow on black, black on yellow, yellow on
  blue, white on blue, green on black. For color blindness: red and
  green (green weak, or red weak) and blue and yellow, which move the
  colors you can't tell apart into ones you can. Contrast and brightness
  can be changed too. In full screen at zoom 1, the colors change the whole
  screen without magnifying it.
- Following: the view follows the mouse pointer, the keyboard focus, and
  the text cursor while you type. Each can be turned off. "Draw a box
  around the keyboard focus" (off unless chosen) draws a thick yellow
  and black box around what has the keyboard, in the magnified view, so
  it is easy to find.
- Reading aloud: reads the highlighted text with the voice, speed, pitch
  and volume you choose. It can read text as soon as you highlight it.
  If nothing is highlighted, it can read the text you copied instead.
- Pointer styles, with the magnifier on or off: a bigger pointer (up to
  8 times), a pointer with an outline, a pointer in one color with an
  outline, a pointer that is the opposite of the background (black on
  light places, white on dark ones), and an inverting pointer that shows
  the opposite colors of whatever is under it, such as text. You choose
  the colors and the outline thickness. The pointer keeps the shape the
  program gives it: the arrow, the text cursor, the hand on a link.
- Clicks and typing go straight through the magnifier to your programs.

KEYS

All the keys are Super (the Windows key) + Alt + another key. Sona's
desktop, Linda and Orca do not use these.

  Super+Alt+M    turn the magnifier on or off
  Super+Alt+Plus (the Equals key)   zoom in
  Super+Alt+Minus                   zoom out
  Super+Alt+V    switch between full screen and lens
  Super+Alt+I    invert colors on or off
  Super+Alt+C    next color scheme
  Super+Alt+S    read the highlighted text aloud; press again to stop
  Super+Alt+Right Bracket   make the lens bigger
  Super+Alt+Left Bracket    make the lens smaller
  Super+Alt+P    next pointer style
  Super+Alt+Period   make the pointer bigger
  Super+Alt+Comma    make the pointer smaller
  Super+Alt+O    open the settings window

Each change is shown in big yellow letters at the top of the screen, and
said aloud. To stop it being said, turn off "Say magnifier changes
aloud" on the Reading aloud page of the settings.

On Sona's desktop the keys belong to the desktop itself: they work in
every program, and the first press starts Sona Magnifier. Elsewhere (MATE,
other X11 desktops) Sona Magnifier grabs them while it runs.

When it starts, magnification is off until Super+Alt+M, unless "Turn the
magnifier on when it starts" is ticked in its settings.

The same actions work from a terminal, for example:

  sona-magnifier --zoom-in
  sona-magnifier --off
  sona-magnifier --quit

"sona-magnifier --help" lists them all.

THE SETTINGS WINDOW

Open it from the menu (Sona Magnifier), with Super+Alt+O, or with
"sona-magnifier". It has six pages: Zoom and view, Colors, Pointer,
Following, Reading aloud, and Keys and start. Control+Tab moves between
the pages.
Every control has an underlined letter: Alt and that letter goes to it.
Closing the window leaves the magnifier and its keys working. "Quit Sona
Magnifier" ends it.

On the Keys and start page, "Turn the magnifier on when I log in" turns
magnification on by itself at every log in. Switching Sona Magnifier off
in your desktop's Startup programs list keeps it off; ticking this box
again turns it back on.

Your pointer works with the magnifier on or off. When you choose a
pointer other than the normal one, Sona Magnifier also starts at log in
to draw it, even if the magnifier itself is not set to start. Choose
the Normal pointer at size 1 to stop that. "Quit Sona Magnifier" puts
the normal pointer back until the next log in.

The settings are kept in ~/.config/sona-magnifier/settings.json.

IF IT FEELS SLOW

The magnifier needs very little of the computer, and nothing while the
screen stands still. If everything is slow, not only the magnifier, the
computer may be too hot: then it slows itself down. Check that its air
vents are free, and that its fan runs.

"Most updates per second", on the Zoom and view page, says how often the
view may be drawn. A lower number is less work for the computer, a higher
one looks smoother.

HOW IT WORKS

The X server keeps a picture of each window (the Composite extension).
The magnifier has the graphics chip draw these pictures bigger, and leaves
out its own windows. That is why the lens never magnifies itself. Only
what changed is drawn again. The pointer styles work the same way: the
real pointer is hidden, and the chosen one is drawn in a small window that
follows the mouse and lets every click through. It needs an X11 desktop,
such as Sona's own desktop or MATE. It does not work on Wayland.

BUILDING AND TESTING

  nix build                  builds it; the tests that need no screen run too
  tests/run-private-display-test.sh            tests what it does
  tests/run-private-display-test.sh together   tests it with a program that
                             hangs, a screen lock, two monitors and so on
  tests/run-private-display-test.sh changes    looks for leftovers in the view
  tests/run-private-display-test.sh bench      measures how fast it is

The last four test the whole magnifier on a private, hidden display
(Xvfb), with its own folders, its own message bus, and stand-ins for
anything that could speak. They never touch the real screen, sound or
screen reader. Pictures of the hidden screen are saved in
/tmp/smt-drive/shots.
