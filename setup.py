from setuptools import setup
from rft.version import __version__

setup(
    name='rofi-tmux-ng',
    version=__version__,
    description='Manage tmux sessions & windows via Rofi',
    author='Laurito',
    author_email='viniarck@gmail.com',
    keywords='rofi tmux i3 manage switch',
    url='http://github.com/laur89/rofi-tmux-ng',
    packages=['rft', 'rft/bin'],
    license='MIT',
    install_requires=['python-rofi==1.0.1', 'i3ipc>=2.0.1', 'click', 'tendo'],  # cloup
    python_requires='>=3.11',
    extras_require={'test': ['pytest']},
    entry_points='''
        [console_scripts]
        rft=rft.bin.main_client:main
        rofi-tmux=rft.bin.main_client:main
        rft-daemon=rft.bin.main_daemon:main
    ''',
)
