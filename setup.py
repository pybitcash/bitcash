from setuptools import find_packages, setup

version = None
with open("bitcash/__init__.py", "r") as f:
    for line in f:
        if line.startswith("__version__"):
            version = line.strip().split("= ")[1].strip('"')
            break
if version is None:
    raise RuntimeError("Cannot find version information")

try:
    long_description = open("README.md", "r").read()
except Exception:
    long_description = "Bitcoin Cash... failed to read README.md"

setup(
    name="BitCash",
    version=version,
    description="Bitcoin Cash made easier.",
    long_description=long_description,
    long_description_content_type="text/markdown",
    author="Teran McKinney",
    author_email="sega01@go-beyond.org",
    maintainer="Corentin Mercier",
    maintainer_email="corentin@mercier.link",
    url="https://github.com/pybitcash/bitcash",
    download_url=f"https://github.com/pybitcash/bitcash/tarball/{version}",
    license="MIT",
    keywords=[
        "bitcoincash",
        "cryptocurrency",
        "payments",
        "tools",
        "wallet",
    ],
    classifiers=[
        "Development Status :: 4 - Beta",
        "Intended Audience :: Developers",
        "Intended Audience :: End Users/Desktop",
        "License :: OSI Approved :: MIT License",
        "Natural Language :: English",
        "Operating System :: OS Independent",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "Programming Language :: Python :: 3.12",
        "Programming Language :: Python :: 3.13",
        "Programming Language :: Python :: Implementation :: CPython",
        "Programming Language :: Python :: Implementation :: PyPy",
    ],
    python_requires=">=3.10",
    install_requires=["coincurve>=4.3.0", "requests"],
    extras_require={
        "cli": ("appdirs", "click", "privy", "tinydb"),
        "cache": ("lmdb",),
    },
    tests_require=["pytest"],
    packages=find_packages(exclude=("tests", "tests.*")),
    package_data={"bitcash": ["py.typed"]},
    entry_points={
        "console_scripts": ("bitcash = bitcash.cli:bitcash",),
    },
)
