package com.inovix.couchside

import androidx.core.content.FileProvider

/** Lets Android's installer read the downloaded update (a class of our own avoids clashing with plugins' providers). */
class UpdateFileProvider : FileProvider()
