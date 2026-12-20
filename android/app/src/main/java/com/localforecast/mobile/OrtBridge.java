package com.localforecast.mobile;

import ai.onnxruntime.*;
import java.io.*;
import java.nio.*;
import java.util.*;
import android.content.Context;

/** Shared byte protocol: little-endian float32 or int64, explicit tensor shapes. */
public final class OrtBridge {
    private static final OrtEnvironment env = OrtEnvironment.getEnvironment();
    private static final Map<String,OrtSession> sessions = new HashMap<>();
    private static File modelDir;
    public static void initialize(Context context) throws IOException {
        modelDir = new File(context.getFilesDir(), "models-v1");
        modelDir.mkdirs();
        for (String name : new String[]{"encode","decode","first","second"}) {
            File file = new File(modelDir, name + ".onnx");
            if (!file.exists()) {
                File partial = new File(modelDir, name + ".partial");
                try (InputStream in=context.getAssets().open("models/"+name+".onnx"); OutputStream out=new FileOutputStream(partial)) {
                    byte[] buffer=new byte[1024*1024]; int n;
                    while ((n=in.read(buffer))!=-1) out.write(buffer,0,n);
                }
                if (!partial.renameTo(file)) throw new IOException("Cannot prepare model");
            }
        }
    }
    public static synchronized byte[][] run(String stage, String[] names, byte[][] data, long[][] shapes, boolean[] integers) throws OrtException {
        if (!sessions.containsKey(stage)) {
            try (OrtSession.SessionOptions options=new OrtSession.SessionOptions()) {
                options.setIntraOpNumThreads(2);
                options.setInterOpNumThreads(1);
                options.setOptimizationLevel(OrtSession.SessionOptions.OptLevel.ALL_OPT);
                sessions.put(stage,env.createSession(new File(modelDir,stage+".onnx").getPath(), options));
            }
        }
        Map<String,OnnxTensor> input = new LinkedHashMap<>();
        try {
            for (int i=0;i<names.length;i++) {
                ByteBuffer b=ByteBuffer.allocateDirect(data[i].length).order(ByteOrder.LITTLE_ENDIAN);
                b.put(data[i]).rewind();
                input.put(names[i],integers[i] ? OnnxTensor.createTensor(env,b.asLongBuffer(),shapes[i]) : OnnxTensor.createTensor(env,b.asFloatBuffer(),shapes[i]));
            }
            try (OrtSession.Result result=sessions.get(stage).run(input)) {
                byte[][] outputs=new byte[result.size()][];
                for (int i=0;i<outputs.length;i++) {
                    OnnxTensor tensor=(OnnxTensor)result.get(i);
                    if (tensor.getInfo().type==OnnxJavaType.INT64) {
                        LongBuffer source=tensor.getLongBuffer();
                        ByteBuffer out=ByteBuffer.allocate(source.remaining()*8).order(ByteOrder.LITTLE_ENDIAN);
                        out.asLongBuffer().put(source); outputs[i]=out.array();
                    } else {
                        FloatBuffer source=tensor.getFloatBuffer();
                        ByteBuffer out=ByteBuffer.allocate(source.remaining()*4).order(ByteOrder.LITTLE_ENDIAN);
                        out.asFloatBuffer().put(source); outputs[i]=out.array();
                    }
                }
                return outputs;
            }
        } finally { for (OnnxTensor value:input.values()) value.close(); }
    }
}
