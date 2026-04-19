from setuptools import setup

setup(
    name="configforge",
    version="1.0.0",
    description="Universal Config Manager",
    py_modules=["configforge"],
    python_requires=">=3.10",
    entry_points={
        "console_scripts": [
            "configforge=configforge:main",
        ],
    },
    classifiers=[
        "Programming Language :: Python :: 3",
        "License :: Other/Proprietary License",
        "Operating System :: OS Independent",
    ],
)
