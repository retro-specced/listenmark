blueprints = custom_target('blueprints',
  input: files(
    'ui/episode.blp', 'ui/note_editor.blp', 'ui/notes.blp', 'ui/player_bar.blp',
    'ui/preferences.blp', 'ui/shortcuts.blp', 'ui/window.blp',
  ),
  output: '.',
  command: [find_program('blueprint-compiler'), 'batch-compile', '@OUTPUT@', '@CURRENT_SOURCE_DIR@', '@INPUT@'],
)
gnome.compile_resources(app_id, 'marginalia.gresource.xml',
  gresource_bundle: true, install: true, install_dir: pkgdatadir, dependencies: blueprints,
  source_dir: meson.current_build_dir())

configure_file(input: 'marginalia.in', output: 'marginalia',
  configuration: {'PYTHON': python.full_path(), 'PKGDATADIR': pkgdatadir, 'APP_ID': app_id},
  install: true, install_dir: get_option('bindir'), install_mode: 'rwxr-xr-x')
install_subdir('marginalia', install_dir: pkgdatadir, exclude_directories: ['__pycache__',
  'core/__pycache__', 'notes/__pycache__', 'transcript/__pycache__',
  'transcription/__pycache__', 'ui/__pycache__'])
